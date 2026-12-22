# Publish workflows

A category's checks and extracts are enough for most studios. A **workflow** is for when the order matters, or when a step
should run only sometimes.

A workflow is the ordered list of steps a publish runs: validators, extractors and hook
actions, one JSON file per workflow in `<project>/.tik/workflows/<name>.json` (decision
0006, [schema.md](schema.md#publish-workflows)). Without one, a publish runs every scene
validator, every extractor, then every package validator.

The worked example [review.json](https://github.com/TikWorks/tik-manager5/blob/main/docs/examples/workflows/review.json) skips the TODO check
when the `stage` metadata is `blocking`, runs the delivery freeze hook as an action, then
writes the notes. Copy it into `<project>/.tik/workflows/`, then:

```
tik workflow init PROJECT review --plugins docs/examples/plugins   # a starter file
tik workflow check PROJECT review --plugins docs/examples/plugins
tik workflow run PROJECT review --plugins docs/examples/plugins --dcc maya --dry-run --metadata stage=blocking
tik workflow select PROJECT review --path Shots/SQ010 --category Animation
tik workflow which PROJECT Shots/SQ010/SH010/anim/Animation
```

A step has `id`, `plugin`, optional `kind` (`validator`, `extractor`, `action`), `after`
(the steps it waits for), one `when` comparison (`{"metadata": "stage", "not_equals":
"blocking"}`; sources `metadata`, `setting`, `context`; operators `equals`, `not_equals`) and
`settings`. `tik workflow check` refuses broken wiring before anything runs. Every publish
version records the workflow's name, version and hash and each step's plugin version and
sha256. `tik workflow format` writes the files in their canonical form, so they diff well in
git. `tik publish --workflow NAME` runs one headless.
