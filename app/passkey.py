"""Passkeys (WebAuthn): Face ID, Touch ID or Windows Hello as the second way to sign in, beside Notion.

A passkey is added only by somebody who has signed in through Notion, so it belongs to a person of the workspace.
Only its public key is stored here. A sign-in checks the signature and that the person is still in the workspace.
The device is not asked to attest itself (attestation: none): the person matters, not the model of the phone.
"""

import base64
import hashlib
import json
import secrets
import threading
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

SCHEMA = """
CREATE TABLE IF NOT EXISTS passkeys (
    id         TEXT PRIMARY KEY,                -- id of the key (base64url), given by the browser
    user_id    TEXT NOT NULL,                   -- ID of the person in Notion
    name       TEXT NOT NULL,                   -- name, e-mail and avatar for the session
    email      TEXT NOT NULL DEFAULT '',
    avatar     TEXT NOT NULL DEFAULT '',
    label      TEXT NOT NULL DEFAULT '',        -- iPhone, Mac: to tell the keys apart in the list
    public_key BLOB NOT NULL,                   -- SubjectPublicKeyInfo (DER)
    alg        INTEGER NOT NULL,                -- COSE: -7 ES256, -8 EdDSA, -257 RS256
    sign_count INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    used_at    INTEGER
);
CREATE INDEX IF NOT EXISTS passkeys_user ON passkeys(user_id);
"""

MAX_PER_USER = 10
CHALLENGE_S = 300


class PasskeyError(Exception):
    pass


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s):
    if not isinstance(s, str) or len(s) > 100000:
        raise PasskeyError("bad encoding")
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except Exception:
        raise PasskeyError("bad encoding") from None


# ---------- challenges: each is used once ----------
_pending = {}
_lock = threading.Lock()


def new_challenge(kind, user_id=None):
    ch = secrets.token_bytes(32)
    with _lock:
        n = time.time()
        for k in [k for k, v in _pending.items() if v["exp"] < n]:
            del _pending[k]
        while (
            len(_pending) >= 2000
        ):  # the oldest go: many strangers must not take away what somebody has just asked for
            del _pending[next(iter(_pending))]
        _pending[b64u(ch)] = {"kind": kind, "user": user_id, "exp": n + CHALLENGE_S}
    return b64u(ch)


def take_challenge(ch, kind):
    with _lock:
        v = _pending.pop(ch, None)
    if not v or v["exp"] < time.time() or v["kind"] != kind:
        raise PasskeyError("The request expired. Try again.")
    return v


# ---------- CBOR: as much of it as WebAuthn needs ----------
def cbor(data, i=0):
    ib = data[i]
    i += 1
    mt, ai = ib >> 5, ib & 31
    if ai < 24:
        v = ai
    elif ai in (24, 25, 26, 27):
        n = 1 << (ai - 24)
        v = int.from_bytes(data[i : i + n], "big")
        i += n
    else:
        raise PasskeyError("unsupported CBOR")
    if mt == 0:
        return v, i
    if mt == 1:
        return -1 - v, i
    if mt == 2:
        return bytes(data[i : i + v]), i + v
    if mt == 3:
        return data[i : i + v].decode(), i + v
    if mt == 4:
        out = []
        for _ in range(v):
            x, i = cbor(data, i)
            out.append(x)
        return out, i
    if mt == 5:
        out = {}
        for _ in range(v):
            k, i = cbor(data, i)
            x, i = cbor(data, i)
            out[k] = x
        return out, i
    if mt == 7:
        return {20: False, 21: True, 22: None}.get(ai), i
    raise PasskeyError("unsupported CBOR")


def cose_to_key(k):
    """COSE key -> (SPKI DER, alg)"""
    kty, alg = k.get(1), k.get(3)
    if kty == 2 and alg == -7 and k.get(-1) == 1:
        pub = ec.EllipticCurvePublicNumbers(
            int.from_bytes(k[-2], "big"), int.from_bytes(k[-3], "big"), ec.SECP256R1()
        ).public_key()
    elif kty == 1 and alg == -8 and k.get(-1) == 6:
        pub = ed25519.Ed25519PublicKey.from_public_bytes(k[-2])
    elif kty == 3 and alg == -257:
        pub = rsa.RSAPublicNumbers(int.from_bytes(k[-2], "big"), int.from_bytes(k[-1], "big")).public_key()
    else:
        raise PasskeyError("This kind of key is not supported")
    return pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo), alg


def verify_sig(spki, alg, sig, msg):
    pub = serialization.load_der_public_key(spki)
    try:
        if alg == -7:
            pub.verify(sig, msg, ec.ECDSA(hashes.SHA256()))
        elif alg == -8:
            pub.verify(sig, msg)
        elif alg == -257:
            pub.verify(sig, msg, padding.PKCS1v15(), hashes.SHA256())
        else:
            raise PasskeyError("unknown key type")
    except (InvalidSignature, ValueError, TypeError):
        raise PasskeyError("The passkey signature did not check out") from None


def parse_auth_data(ad, rp_id, need_cred=False):
    if len(ad) < 37:
        raise PasskeyError("bad authenticator data")
    if ad[:32] != hashlib.sha256(rp_id.encode()).digest():
        raise PasskeyError("This passkey belongs to another site")
    flags = ad[32]
    if not flags & 0x01 or not flags & 0x04:
        raise PasskeyError("The device did not confirm it was you (Face ID, Touch ID or PIN)")
    out = {"count": int.from_bytes(ad[33:37], "big")}
    if need_cred:
        if not flags & 0x40 or len(ad) < 55:
            raise PasskeyError("No key in the answer")
        n = int.from_bytes(ad[53:55], "big")
        out["cred_id"] = ad[55 : 55 + n]
        try:
            out["cose"], _ = cbor(ad, 55 + n)
        except (IndexError, UnicodeDecodeError, RecursionError):
            raise PasskeyError("bad key data") from None
        if not isinstance(out["cose"], dict) or not 16 <= n <= 1023:
            raise PasskeyError("bad key data")
    return out


def check_client_data(raw, kind, origin):
    try:
        cd = json.loads(raw)
    except (ValueError, RecursionError):
        raise PasskeyError("bad client data") from None
    if not isinstance(cd, dict) or not isinstance(cd.get("challenge"), str):
        raise PasskeyError("bad client data")
    if cd.get("type") != ("webauthn.create" if kind == "register" else "webauthn.get"):
        raise PasskeyError("bad client data")
    if cd.get("origin") != origin:
        raise PasskeyError("This passkey request came from another site")
    if cd.get("crossOrigin"):
        raise PasskeyError("Cross-site passkey requests are not allowed")
    return take_challenge(cd["challenge"], kind)


def answer_of(body):
    """What the browser has got from the device."""
    answer = body.get("response")
    if not isinstance(answer, dict):
        raise PasskeyError("bad client data")
    return answer


# ---------- adding a passkey ----------
def register_options(c, sess, rp_id):
    have = [r[0] for r in c.execute("SELECT id FROM passkeys WHERE user_id = ?", (sess["user_id"],))]
    return {
        "challenge": new_challenge("register", sess["user_id"]),
        "rp": {"id": rp_id, "name": "blacklodge"},
        "user": {
            "id": b64u(hashlib.sha256(("blacklodge:" + sess["user_id"]).encode()).digest()[:16]),
            "name": sess.get("email") or sess["name"],
            "displayName": sess["name"],
        },
        "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in (-7, -8, -257)],
        "authenticatorSelection": {
            "residentKey": "required",
            "requireResidentKey": True,
            "userVerification": "required",
        },
        "attestation": "none",
        "timeout": 120000,
        "excludeCredentials": [{"type": "public-key", "id": x} for x in have],
    }


def register(c, sess, body, rp_id, origin):
    r = answer_of(body)
    ch = check_client_data(unb64u(r.get("clientDataJSON") or ""), "register", origin)
    if ch["user"] != sess["user_id"]:
        raise PasskeyError("The request expired. Try again.")
    try:
        att, _ = cbor(unb64u(r.get("attestationObject") or ""))
    except (IndexError, UnicodeDecodeError, RecursionError):
        raise PasskeyError("bad attestation") from None
    if not isinstance(att, dict) or not isinstance(att.get("authData"), bytes):
        raise PasskeyError("bad attestation")
    ad = parse_auth_data(att["authData"], rp_id, need_cred=True)
    try:
        spki, alg = cose_to_key(ad["cose"])
    except (KeyError, ValueError, TypeError, AttributeError):
        raise PasskeyError("This kind of key is not supported") from None
    cid = b64u(ad["cred_id"])
    if c.execute("SELECT COUNT(*) FROM passkeys WHERE user_id = ?", (sess["user_id"],)).fetchone()[0] >= MAX_PER_USER:
        raise PasskeyError(f"At most {MAX_PER_USER} passkeys per person")
    if c.execute("SELECT 1 FROM passkeys WHERE id = ?", (cid,)).fetchone():
        raise PasskeyError("This passkey is already added")
    label = " ".join(str(body.get("label") or "").split())[:40] or "Passkey"
    c.execute(
        "INSERT INTO passkeys (id, user_id, name, email, avatar, label, public_key, alg, sign_count, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            cid,
            sess["user_id"],
            sess["name"],
            sess.get("email") or "",
            sess.get("avatar") or "",
            label,
            spki,
            alg,
            ad["count"],
            int(time.time() * 1000),
        ),
    )
    return listing(c, sess["user_id"])


# ---------- signing in ----------
def login_options(rp_id):
    return {
        "challenge": new_challenge("login"),
        "rpId": rp_id,
        "userVerification": "required",
        "timeout": 120000,
        "allowCredentials": [],
    }


def login(c, body, rp_id, origin):
    """The row of the passkey, after its signature and counter have been checked."""
    r, cid = answer_of(body), body.get("id")
    if not isinstance(cid, str):
        raise PasskeyError("bad client data")
    row = c.execute("SELECT * FROM passkeys WHERE id = ?", (cid,)).fetchone()
    cdj = unb64u(r.get("clientDataJSON") or "")
    check_client_data(cdj, "login", origin)  # the challenge is spent in any case
    if not row:
        raise PasskeyError("This passkey is not known here. Sign in with Notion and add it again.")
    ad_raw = unb64u(r.get("authenticatorData") or "")
    ad = parse_auth_data(ad_raw, rp_id)
    verify_sig(row["public_key"], row["alg"], unb64u(r.get("signature") or ""), ad_raw + hashlib.sha256(cdj).digest())
    if ad["count"] and row["sign_count"] and ad["count"] <= row["sign_count"]:
        raise PasskeyError("This passkey looks copied. Sign in with Notion.")
    c.execute(
        "UPDATE passkeys SET sign_count = ?, used_at = ? WHERE id = ?", (ad["count"], int(time.time() * 1000), cid)
    )
    return row


def listing(c, user_id):
    return {
        "passkeys": [
            {"id": r["id"], "label": r["label"], "created_at": r["created_at"], "used_at": r["used_at"]}
            for r in c.execute(
                "SELECT id, label, created_at, used_at FROM passkeys WHERE user_id = ? ORDER BY created_at", (user_id,)
            )
        ]
    }


def delete(c, user_id, cid):
    c.execute("DELETE FROM passkeys WHERE id = ? AND user_id = ?", (cid, user_id))
    return listing(c, user_id)
