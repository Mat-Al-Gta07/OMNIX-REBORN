"""Verify a running local OMNIX Reborn server without external dependencies."""
import json
import os
import urllib.request

BASE = os.environ.get("OMNIX_URL", "http://127.0.0.1:8000").rstrip("/")
def request(path, payload=None):
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("OMNIX_API_KEY")
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(BASE + path, data=None if payload is None else json.dumps(payload).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=120) as response:
        return json.load(response)

def main():
    models = request("/v1/models").get("data", [])
    if not models:
        raise RuntimeError("No model available")
    model = os.environ.get("OMNIX_MODEL") or models[0]["id"]
    result = request("/v1/chat/completions", {
        "model": model,
        "messages": [
            {"role": "system", "content": "Sos OMNIX. Respondé en español."},
            {"role": "user", "content": "Hola, ¿cómo te llamás?"}
        ],
        "stream": False
    })
    answer = result["choices"][0]["message"]["content"]
    if not isinstance(answer, str) or not answer.strip():
        raise RuntimeError("Empty model response")
    print("API OK:", model)
    print("Response:", answer)

if __name__ == "__main__":
    main()
