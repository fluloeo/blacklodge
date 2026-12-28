-- Run as the schema owner after migrating. Create blacklodge_api separately as a
-- login role without membership in the owner role.
GRANT USAGE ON SCHEMA public TO blacklodge_api;
GRANT SELECT ON workspaces, memberships, tasks TO blacklodge_api;
GRANT UPDATE (done, revision, title) ON tasks TO blacklodge_api;
GRANT INSERT (workspace_id, id, title, meeting_id, assignee_label, created_at) ON tasks TO blacklodge_api;
GRANT EXECUTE ON FUNCTION
    create_team(uuid,text,text,uuid,text), team_invites(uuid), issue_invite(uuid,uuid,text,text),
    revoke_invite(uuid,uuid), inspect_invite(text), accept_invite(text,text),
    team_members(uuid), manage_member(uuid,text,text,text), enter_team(uuid,text),
    team_events(uuid,date,text,text,bigint), team_event_days(uuid,text,text,date)
TO blacklodge_api;
GRANT SELECT ON meetings, meeting_reschedules, roadmap_stages, roadmap_items TO blacklodge_api;
GRANT SELECT ON library_groups, library_files, library_papers, library_markdown,
    library_visualizations, library_visualization_files TO blacklodge_api;
GRANT EXECUTE ON FUNCTION lock_team_writer(uuid), schedule_meeting(uuid,bigint),
    reschedule_meeting(uuid,bigint,bigint,bigint), finish_meeting(uuid,bigint), add_task_to_roadmap(uuid,uuid) TO blacklodge_api;
GRANT SELECT ON task_reports, task_papers, task_moves TO blacklodge_api;
GRANT INSERT, DELETE ON task_reports, task_papers TO blacklodge_api;
GRANT SELECT, INSERT, DELETE, UPDATE (title) ON task_descriptions TO blacklodge_api;
GRANT SELECT, INSERT, UPDATE (page_id, block_id, title) ON task_sources TO blacklodge_api;
GRANT SELECT, INSERT, UPDATE (items) ON notion_orders TO blacklodge_api;
GRANT SELECT, INSERT, UPDATE (papers, title, url, authors, year, note, revision) ON notion_columns TO blacklodge_api;
GRANT EXECUTE ON FUNCTION notion_columns_of(uuid) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION notion_sources(uuid), connect_notion(uuid,uuid,text,text,text,bytea,text), start_notion_oauth(uuid,text),
    take_notion_oauth(text), renew_notion_key(uuid,bytea,bytea), notion_bot_is_used(text), disconnect_notion(uuid,uuid),
    choose_notion_pages(uuid,uuid,integer,boolean,jsonb,text), notion_manager(uuid,boolean), agent_chooses_notion(uuid),
    let_agent_choose_notion(uuid,uuid,boolean) TO blacklodge_api;
GRANT SELECT, INSERT, DELETE ON task_links TO blacklodge_api;
GRANT SELECT, INSERT, UPDATE (revision, body, saved_at) ON task_results TO blacklodge_api;
GRANT EXECUTE ON FUNCTION set_task_meeting(uuid,uuid,bigint), place_task(uuid,uuid,bigint),
    delete_seen_task(uuid,uuid,text), delete_seen_point(uuid,bigint,text), delete_seen_stage(uuid,bigint,bigint,text),
    delete_seen_meetings(uuid,jsonb,boolean) TO blacklodge_api;
GRANT SELECT ON task_states TO blacklodge_api;
GRANT INSERT (former_people, request_hash), UPDATE (former_people) ON tasks TO blacklodge_api;
-- These delete without a look at what the person has seen. Only the functions above call them.
REVOKE EXECUTE ON FUNCTION delete_task(uuid,uuid,integer), delete_past_meeting(uuid,bigint), clear_journal(uuid),
    delete_roadmap_item(uuid,bigint) FROM blacklodge_api;
GRANT INSERT (assignee_user_id, assignee_label, done), UPDATE (assignee_user_id, assignee_label) ON tasks TO blacklodge_api;
GRANT EXECUTE ON FUNCTION task_roster(uuid), carry_task(uuid,uuid,bigint,integer) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION save_library_markdown(uuid,bigint,bigint,text,boolean),
    delete_library_markdown(uuid,bigint,bigint) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION create_library_paper(uuid,uuid,text,bigint,jsonb),
    attach_library_pdf(uuid,bigint,text,bigint) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION create_library_visualization(uuid,bigint,uuid,text,text,bigint,text),
    revise_library_visualization(uuid,bigint,bigint,bigint,text,bigint,text) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION enqueue_background_job(uuid,text,text,text,text,jsonb,smallint,integer,integer) TO blacklodge_api;
GRANT SELECT ON paper_indexes, paper_chunks, paper_edges TO blacklodge_api;
GRANT EXECUTE ON FUNCTION queue_paper_index(uuid,bigint,text), queue_library_backfill(uuid,text), paper_reading(uuid,text) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION issue_mcp_grant(uuid,uuid,text,text,boolean,boolean,boolean,boolean,boolean), list_mcp_grants(uuid),
    revoke_mcp_grant(uuid,uuid), verify_mcp_grant(uuid,text),
    change_mcp_grant(uuid,uuid,text,boolean,boolean,boolean,boolean,boolean,boolean) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION edit_library_metadata(uuid,bigint,integer,text,text) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION create_roadmap_stage(uuid,uuid,text,text,text,text),
    change_roadmap_stage(uuid,bigint,bigint,text,text,text,text,text),
    move_library_paper(uuid,bigint,integer,bigint) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION queue_arxiv_pdf(uuid,bigint), arxiv_pdf_download_status(uuid,bigint) TO blacklodge_api;
GRANT SELECT, INSERT, DELETE ON task_helpers TO blacklodge_api;
GRANT EXECUTE ON FUNCTION rename_team(uuid,text) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION add_person(uuid,text,text), change_person(uuid,text,text,text) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION pin_roadmap_stage(uuid,bigint,boolean), pin_roadmap_item(uuid,bigint,boolean),
    set_roadmap_people(uuid,bigint,bigint,text[]) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION reopen_meeting(uuid,bigint) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION undo_reschedule(uuid,bigint,bigint), replace_meeting(uuid,bigint,bigint), add_roadmap_item(uuid,bigint,text),
    edit_roadmap_item(uuid,bigint,text,text,boolean) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION edit_library_paper(uuid,bigint,integer,jsonb,jsonb), delete_library_papers(uuid,bigint[]),
    place_library_papers(uuid,bigint[],bigint), create_library_section(uuid,text),
    edit_library_section(uuid,bigint,text,integer), delete_library_section(uuid,bigint,boolean),
    rename_library_visualization(uuid,bigint,bigint,text), delete_library_visualization(uuid,bigint,bigint),
    restore_library_visualization(uuid,bigint,bigint,bigint,bigint) TO blacklodge_api;
GRANT EXECUTE ON FUNCTION site_access(text,uuid), issue_team_key(uuid,text,text,integer,integer,bigint), revoke_team_key(uuid),
    site_team_keys(), site_teams(), site_change_team(uuid,text,text), site_block_account(text,boolean),
    site_blocked_accounts(), site_account_changes(), site_account_change(text), site_account_told(text), removed_teams(),
    site_limit_team(uuid,integer,bigint), team_limits(uuid) TO blacklodge_api;
