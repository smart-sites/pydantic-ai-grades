# Publishing pydantic-ai-grades

Releases go to PyPI through trusted publishing (`.github/workflows/publish.yml`, GitHub environment `pypi`). No API token is stored anywhere.

## 1. First release only: add the PyPI pending publisher

Signed in at https://pypi.org/manage/account/publishing/ > "Add a new pending publisher" > GitHub:

| Field | Value |
|---|---|
| PyPI Project Name | `pydantic-ai-grades` |
| Owner | `smart-sites` |
| Repository name | `pydantic-ai-grades` |
| Workflow name | `publish.yml` |
| Environment name | `pypi` |

## 2. Tag the release

The tag must match `__version__` in `src/pydantic_ai_grades/__init__.py` (the workflow checks it).

```bash
git tag v0.1.0 && git push origin v0.1.0
```

Then check https://github.com/smart-sites/pydantic-ai-grades/actions and https://pypi.org/project/pydantic-ai-grades/.

## 3. After it is on PyPI: open the Pydantic AI docs listing

Branch `docs-grades-toolset` on the fork `mikemelen/pydantic-ai` adds a "Grades.com" entry to Third-Party Toolsets in `docs/toolsets.md` (one commit, like the `pydantic-ai-ejentum` and ClickHouse Loom entries). The PR body is in `listing-pr/pr-body.md` (local, not committed).

```bash
gh pr create -R pydantic/pydantic-ai --head mikemelen:docs-grades-toolset --base main \
  --title "List Grades.com's \`GradesToolset\` in Third-Party Toolsets" \
  --body-file listing-pr/pr-body.md
```

If upstream `docs/toolsets.md` moved on, rebase first: `cd listing-pr/pydantic-ai && git fetch --depth 1 upstream main && git rebase upstream/main && git push -f origin docs-grades-toolset`.
