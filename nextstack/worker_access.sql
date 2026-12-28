-- Run as the schema owner after creating a separate blacklodge_worker login role.
GRANT USAGE ON SCHEMA public TO blacklodge_worker;
GRANT EXECUTE ON FUNCTION claim_background_job(text,text[],uuid,integer),
    extend_background_lease(bigint,uuid,integer), settle_background_job(bigint,uuid,text,text) TO blacklodge_worker;
GRANT EXECUTE ON FUNCTION paper_index_source(bigint,uuid), publish_paper_index(bigint,jsonb),
    paper_graph_chunks(bigint,uuid,bigint), publish_paper_edges(bigint,jsonb) TO blacklodge_worker;
GRANT EXECUTE ON FUNCTION paper_graph_similarities(bigint,uuid,bigint) TO blacklodge_worker;
GRANT EXECUTE ON FUNCTION arxiv_pdf_source(bigint,uuid), publish_arxiv_pdf(bigint,text,bigint,text) TO blacklodge_worker;
GRANT EXECUTE ON FUNCTION forget_library_file(bigint) TO blacklodge_worker;
