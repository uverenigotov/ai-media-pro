# Zmeelov: approval-gated SEO changes

## Workflow

The SEO specialist now supports the following controlled cycle for one registered site:

1. Analyze the latest site audit and saved organic competitor evidence.
2. Build a page-specific SEO brief.
3. Read the current HTML from the GitHub Pages repository and create an exact unified diff.
4. Keep the proposal in SQLite with state previewed; no remote write occurs at this stage.
5. Require both an explicit checkbox and the exact confirmation phrase ВНОСИТЬ.
6. Re-read the GitHub file and compare its blob SHA and content hash with the preview. If the file changed, abort and require a fresh preview.
7. Write only the previewed HTML to the repository's configured Pages branch.
8. Read the repository file back and verify the public page. If Pages/CDN has not updated yet, mark verification_pending and allow a later verification retry.

## Automation boundary

- The first executor is limited to the primary ArmavirteleRemont site already registered as is_primary and business_slug=armavirtele-remont.
- The single automation target is stored in serp_seo_change_settings. It is initialized from the unique primary ArmavirteleRemont GitHub Pages entry.
- Additional ArmavirteleRemont sites, Wix, and Clients.site remain advisory/manual. The specialist can prepare recommendations, but this executor will not write to them.
- GitHub Pages project URLs are mapped to owner/repository/file from the registered site URL and selected page URL. The current ArmavirteleRemont project site maps to armavirteleremont/remontledtv, branch main.
- First automated fields: title, meta description, and h1 only when the page contains exactly one simple, text-only H1. Multi-H1 or nested-markup H1 changes are shown as manual work.
- No campaign settings, bids, budgets, or ad text are changed by this workflow.

## Streamlit configuration

For write permission, configure GITHUB_TOKEN in Streamlit Secrets (or GH_TOKEN) with repository Contents: Read and write permission for the site repository. Do not put the token into chat, UI fields, logs, or proposal records.

Without the secret, audit and preview remain available, but the apply button is disabled.

## Persistence and audit trail

serp_seo_change_proposals stores the site/page, keyword, before/after HTML, diff, source blob SHA and content hash, approval/apply/verification timestamps, state, and result metadata. The previous HTML is retained as a recovery reference; GitHub's commit history also preserves the previous repository version.

## States

- previewed — proposal saved; no website write.
- approved — explicit confirmation received; write in progress.
- applied — GitHub accepted the write and returned the new content SHA.
- verified — repository and public page match the approved changes.
- verification_pending — repository write exists, but public page is not yet confirmed.
- rejected — proposal rejected before writing.
- failed — GitHub did not confirm the write; reconcile the repository state before preparing a new proposal.

The workflow does not promise ranking gains. After publication, the normal SERP/analytics cycle must measure the result separately.