# Deployment

## Where

blacklodge needs a machine that is always on, keeps its disk and runs Docker.

| Place | Does it fit? |
|---|---|
| **A virtual server (VPS)** | Yes, the simplest way. Any provider will do |
| **A server of your university or at home** | Yes, if ports 80 and 443 can be reached from the internet |
| **Kubernetes or a container platform** | Possible, but there is no ready configuration. Run the API as exactly one copy and give the API, the worker and the sign-in one common disk |
| **Serverless hosting, such as Vercel or AWS Lambda** | No: there is a background worker, files on a disk and a queue in memory |
| **Static hosting, such as GitHub Pages** | No, for the same reasons |

| | Minimum | Comfortable |
|---|---|---|
| Processor | 1 virtual CPU, x86-64 or ARM | 2 virtual CPUs |
| Memory | 1 GB and 1–2 GB of swap | 2 GB; 4 GB if you build the image on the server |
| Disk | 10 GB | 20 GB and 1 GB more for each team |
| System | Linux with Docker Engine and Compose | Ubuntu 24.04 LTS |

The server must be able to reach Notion, arXiv and, for the certificate, Let's Encrypt. Some countries and providers block one of them, so check this before you pay for a year.

## How

1. **Domain.** Create an `A` record that points to the address of the server.
2. **Docker.** Install [Docker Engine](https://docs.docker.com/engine/install/) with the Compose plugin.
3. **Firewall.** Open ports 22, 80 and 443. The database and the API are not published outside the containers.
4. **Site.** Download this repository, then:

   ```sh
   make env      # passwords
   $EDITOR .env  # the domain and the keys of Notion
   make up       # download the image and start
   ```

5. **Administrator.** Sign in, add a passkey and create the first team.

[Self-hosting](self-hosting.md) explains the keys of Notion, the administrator, backups and updates in detail.

Check the result:

```sh
docker compose ps                                                       # every service is up, setup has exited with 0
curl -s -o /dev/null -w '%{http_code}\n' https://<domain>/workspace/     # 200
curl -s -o /dev/null -w '%{http_code}\n' https://<domain>/api/v2/me      # 401: nobody is signed in
```

## A server with 1 GB of memory

Add 1–2 GB of swap: reading a large PDF needs memory for a short time. The ready image is enough for such a server, nothing is built on it.

An image with changes of your own is better built on your computer and sent over. Use `linux/arm64` for an ARM server, and the name that `compose.yaml` has:

```sh
image=$(sed -n 's/^  image: //p' compose.yaml)
docker build --platform linux/amd64 --tag "$image" .
docker save "$image" | gzip | ssh <server> 'gunzip | docker load'
ssh <server> 'cd blacklodge && make up'
```

## Behind another proxy

If the server already has nginx or Traefik, leave out the service `proxy`, publish `api:8090` and `auth:8080` on `127.0.0.1` and repeat the rules of [`docker/Caddyfile`](../docker/Caddyfile): `/api/v2/*`, `/workspace/*`, `/admin` and `/static/*` go to the API, everything else to the sign-in. Allow request bodies of 105 MB. Set the header `Host` and pass on `X-Forwarded-For` and `X-Forwarded-Proto`.

## After the start

- Make a backup every day with `make backup` from cron, and copy it to another machine together with `.env`.
- Try to restore it once.
- Install the security updates of the system and of Docker.
