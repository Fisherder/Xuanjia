# DeepSeek Harness Service

### Native teaching courseware

The internal authenticated POST route /v1/courseware-turn admits one bounded request
for either plan or author. Each request-scoped AgentLoop registers only one
native tool, propose_courseware or compose_courseware. The plugin validates
tool arguments and returns structured teaching data plus a measured model
receipt. AISecEdu owns confirmation, artifact persistence, live preview, and
revision history. The plugin never receives platform credentials and has no
execution, workspace, file, or networking tools.

The internal /v1/courseware-compile endpoint uses the same native slide compiler
as the existing Courseware Studio. It has no model call and produces editable
canvas elements. Rebuild its checked-in bundle with
bash ops/build-teaching-courseware-compiler.sh after installing the agent-runtime
and co-creation workspace dependencies.
