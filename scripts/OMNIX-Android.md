# OMNIX Android Lite (experimental)

This profile uses OpenJarvis's original SimpleAgent, conversation classes and
LlamaCppEngine, with a local clock skill and a compact HTTP entry point. It
does not install the complete OpenJarvis desktop stack. Its desktop profile
remains unchanged. Apache-2.0 licensing and upstream attribution are retained.

## Existing Termux installation

Requires Python 3.11–3.13 and a working llama.cpp installation with a local
GGUF chat model. The defaults match the existing OMNIX setup.

Stop the old llama-server with Ctrl+C in its session before starting this
profile, because the APK expects port 8080. Keep all existing files, the APK,
and the old virtual environment.

```sh
cd ~/OMNIX-REBORN
git pull --ff-only
python -m venv .venv-android
.venv-android/bin/python -m pip install --only-binary=:all: -r scripts/omnix-android-requirements.txt
.venv-android/bin/python scripts/omnix_android.py --launch --timezone America/Argentina/Buenos_Aires
```

Leave the session running, then open OMNIX. The server announces when ready.
The managed llama-server runs on 127.0.0.1:8081, while the APK talks to the
OpenJarvis profile on 127.0.0.1:8080. Ctrl+C stops both processes. If your
binary or model is elsewhere, pass `--llama-bin /path/to/llama-server` and
`--model /path/to/model.gguf`. No model is downloaded by this command.

Check in a second session if necessary:

```sh
cd ~/OMNIX-REBORN
OMNIX_URL=http://127.0.0.1:8080 .venv-android/bin/python scripts/omnix_smoke.py
curl http://127.0.0.1:8080/health
```

The current APK doesn't need rebuilding for this API. Chat supports its existing
non-streaming text requests, recent history and personalized system prompt;
explicit local time and date questions are answered without generating text
with the model. If a query takes too long, inference has a bounded timeout.

## Optional web search (alpha)

Start the existing chat engine with `--web-search` to enable explicit commands
such as `Buscá en internet qué es la Luna` or `Consultá en la web astronomía`.
The APK does not need an update. Only the requested search query goes to
DuckDuckGo's HTML search, with strict Safe Search requested. Conversation history,
voice samples, app files and personal tool results are not transmitted. The
local Qwen model receives up to two short snippets and the query, not the prior
conversation. Source links are appended by the backend. Ordinary questions stay
local; leave the flag out to disable all web searching.

This experimental HTML integration isn't a guaranteed or supported search API:
it can change, block requests or fail when offline. It does not bypass challenges,
follow result links, or verify full articles. Safe Search and the basic private
query checks are not infallible; never include private identifiers or secrets in
search requests. Network failures are reported rather than invented results.
Mocked provider tests cover parsing, explicit activation, strict parameters,
separation of history and failure handling; live Android behavior remains untested.

## Limits

This is a first mobile runtime, not the complete OpenJarvis server. The actual
quality and latency still depend on the local GGUF. It does not provide
tool-calling orchestration, messages, email, automation, biometric or voice
authentication, cloud services, or persistent conversations on the server.
The API binds only to loopback and rejects web origins, but it does not
authenticate other local applications. Do not connect private data or powerful
tools to it until authenticated access and explicit permissions are in place.
Android may suspend background processes; this is not an always-on guarantee.

## Development test

```sh
.venv-android/bin/python scripts/test_omnix_android_lite.py -v
```

The test starts a mock local llama.cpp HTTP endpoint and invokes the genuine
OpenJarvis agent and engine adapter through the mobile API. It is an integration
test of the API, not a benchmark of model quality or a test on Android hardware.
