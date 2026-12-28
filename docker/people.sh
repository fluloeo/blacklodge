#!/bin/sh
# Who may come into the site: the teams with their people and roles, blocked accounts and passkeys. It works while the site is closed.
#   sh docker/people.sh                               the list
#   sh docker/people.sh block <person>                the account cannot sign in any more; unblock lets it in again
#   sh docker/people.sh remove <person> <team>        out of the team
#   sh docker/people.sh role <person> <team> <role>   owner, admin, member or curator. The owner from before becomes an admin
#   sh docker/people.sh close <team>                  nobody opens the team, its data stay; open is the opposite
# A person and a team are named by the ID from the list.
set -eu
cd "$(dirname "$0")/.."
what=${1:-list}
help() { sed -n '3,8s/^# *//p' docker/people.sh; }
usage() { help >&2; exit 1; }
case "$what:$#" in list:[01]|block:2|unblock:2|close:2|open:2|remove:3) ;;
  role:4) case "$4" in owner|admin|member|curator) ;; *) usage ;; esac ;;
  *) usage ;;
esac
sql() { docker compose exec -T db psql -v ON_ERROR_STOP=1 -U postgres -d blacklodge -qAt "$@"; }
auth() { docker compose exec -T auth python docker/site_data.py "$@"; }
# In the log of a team these changes are signed as those of the administrator panel.
change() { sql -1 -v person="$1" -v team="$2" -v word="$3" > "$answer"; }

answer=$(mktemp)
trap 'rm -f "$answer"' EXIT
[ "$what" = list ] || . docker/lock.sh           # not in the middle of a copy or a restore
case "$what" in
  block|unblock)
    [ "$what" = block ] && block=true || block=false
    # Two places: the site and MCP look into the database, the sign-in into its own.
    change "$2" "" "$block" <<'END'
SELECT set_config('blacklodge.user_id', 'Site administrator', true), set_config('blacklodge.site_admin', 'on', true);
SELECT site_block_account(:'person', :'word');
END
    auth "$what" "$2" </dev/null
    change "$2" "" "" <<'END'
SELECT set_config('blacklodge.user_id', 'Site administrator', true), set_config('blacklodge.site_admin', 'on', true);
SELECT site_account_told(:'person');
END
    ;;
  remove)
    change "$2" "$3" "" <<'END'
WITH gone AS (UPDATE memberships SET active = false, removed = true, role = 'member'
    WHERE workspace_id::text = :'team' AND user_id = :'person' AND active AND role <> 'owner' RETURNING workspace_id, user_id)
INSERT INTO team_audit (workspace_id, actor, subject, action) SELECT workspace_id, 'Site administrator', user_id, 'remove' FROM gone RETURNING 'changed';
END
    grep -q changed "$answer" || { echo "There is no such person in that team, or it is the owner: give the team another owner first" >&2; exit 1; } ;;
  role)
    if [ "$4" = owner ]; then change "$2" "$3" "" <<'END'
SELECT set_config('blacklodge.user_id', 'Site administrator', true), set_config('blacklodge.site_admin', 'on', true);
SELECT site_change_team(:'team'::uuid, 'transfer', :'person');
END
    else
      change "$2" "$3" "$4" <<'END'
WITH now AS (SELECT * FROM memberships WHERE workspace_id::text = :'team' AND user_id = :'person' AND active AND role <> 'owner' FOR UPDATE),
    done AS (UPDATE memberships m SET role = :'word' FROM now WHERE m.workspace_id = now.workspace_id AND m.user_id = now.user_id RETURNING m.workspace_id)
INSERT INTO team_audit (workspace_id, actor, subject, action) SELECT workspace_id, 'Site administrator', user_id,
    CASE WHEN :'word' = 'admin' THEN 'promote' WHEN :'word' = 'member' AND role = 'admin' THEN 'demote' ELSE :'word' END FROM now RETURNING 'changed';
END
      grep -q changed "$answer" || { echo "There is no such person in that team, or it is the owner: give the team another owner first" >&2; exit 1; }
    fi ;;
  close|open)
    change "" "$2" "$what" <<'END'
SELECT set_config('blacklodge.user_id', 'Site administrator', true), set_config('blacklodge.site_admin', 'on', true);
SELECT site_change_team(:'team'::uuid, :'word', NULL);
END
    ;;
esac
sql > "$answer" <<'END'
SELECT json_build_object(
    'teams', (SELECT coalesce(json_agg(json_build_object('id', w.id, 'name', w.name, 'closed', w.closed_at IS NOT NULL, 'people',
        (SELECT coalesce(json_agg(json_build_array(m.user_id, m.name, m.role) ORDER BY array_position(ARRAY['owner', 'admin', 'member', 'curator'], m.role), m.name), '[]')
            FROM memberships m WHERE m.workspace_id = w.id AND m.active)) ORDER BY w.name), '[]') FROM workspaces w),
    'blocked', (SELECT coalesce(json_agg(user_id), '[]') FROM blocked_accounts));
END
auth people < "$answer"
if [ $# = 0 ]; then echo; help; fi
