"""The site's tools for agents. Each one works through the v2 API of the connected team."""

from nextstack.mcp_tools import descriptions, library, meetings, notion, visualizations  # noqa: F401  (they fill TOOLS)
from nextstack.mcp_tools.base import TOOLS, Site, SiteTool, ToolError, arguments

__all__ = ["INSTRUCTIONS", "TOOLS", "Site", "SiteTool", "ToolError", "arguments"]

INSTRUCTIONS = """blacklodge is the site of a research team. This connection works with one team. It holds: the next \
meeting and its reschedules; tasks for the next meeting per person; the research roadmap (stages with points); \
a library of papers (PDFs, notes, method visualizations), arranged in sections (library_sections; a paper is in one \
section or in none); and the team's shared Notion pages: read and search them, add to them, rewrite and \
delete parts of them (notion_blocks gives the ids for notion_insert, notion_edit_block, notion_delete_blocks), and work with their \
tables (notion_tables, notion_table_read, notion_table_create, notion_table_add_rows, notion_table_update_rows, ...). \
A page marked read_only cannot be changed here. With the right to choose pages, notion_page_choices and notion_choose_pages open and close \
pages of Notion for the team. notion_table_setup says which column is what, when a table is read wrong. Which changing tools are listed depends on the permissions given to this connection. \
A method visualization is a slide show that animates how a paper's method works: one HTML file on the site's \
player (/static/viz.js), one <script data-slide> per slide, formulas in LaTeX as in markdown. All presentations \
follow one house style (look, text, motion, limits): read `library_viz_guide` before making or changing one; the \
write tools need the style id given there, and their answers list what does not match the style yet. Then edit single \
slides or single lines (library_viz_slide_put, library_viz_edit) rather than resending the whole file, and pass \
base_rev from library_viz_get so that parallel edits do not overwrite each other. Every change is kept: \
library_viz_history and library_viz_restore undo it. \
Each paper has a status (status: '' not decided, work = taken into work, dropped = did not fit) and a flag \
needs_viz: the team asks for an interactive presentation of it. When asked to make the presentations the team \
wants, take library_list(needs_viz=true) and make one per paper with library_viz_set (the flag clears itself). \
A paper can also carry one markdown document (notes, a draft, a summary; LaTeX inside as $…$ and $$…$$), and a \
document can be a library item on its own: library_md_get, library_md_set (no id = a new document), library_md_edit \
for small exact changes (pass base_rev), library_md_history / library_md_restore. library_md_tables finds articles in the tables of a document, library_add_from_md takes them into the library. \
Tasks are one register: every point of the roadmap is a task, and a task is on a meeting (next or past), on the roadmap, or on both. \
What is attached to it is seen in both places. task_add makes a task for the next meeting, for a past one, or only on the roadmap; \
task_move and task_put_into_stage change where it is; task_set_result writes what came out of it, \
task_result_history and task_result_restore undo that. \
Papers that a task needs are attached to it with task_attach_papers; meeting_get shows them under the task. \
The detailed description of a task lies in Notion: find it with notion_descriptions and link it with \
task_link_description; meeting_get shows it as described_in_notion. task_take_from_notion makes a task straight from \
its description; task_source_get and task_source_set are the team's list of tasks in Notion. \
Notes, abstracts and roadmap texts may contain LaTeX formulas as in markdown ($…$, $$…$$); the site renders them. \
Write roadmap and meeting texts in the language the team already uses there. \
Times are in the time zone of the site, which every answer names, unless another one is given. Start with `overview`."""
