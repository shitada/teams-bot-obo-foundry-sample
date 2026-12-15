"""Create or update a Microsoft Foundry Agent with Code Interpreter tool via Foundry Project REST API."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request


def get_foundry_token() -> str:
    result = subprocess.run(
        [
            "az",
            "account",
            "get-access-token",
            "--resource",
            "https://ai.azure.com",
            "--query",
            "accessToken",
            "-o",
            "tsv",
        ],
        capture_output=True,
        text=True,
        check=True,
        shell=True,
    )
    return result.stdout.strip()


def create_agent(project_endpoint: str, agent_name: str, model: str) -> dict:
    token = get_foundry_token()
    url = f"{project_endpoint.rstrip('/')}/agents/{agent_name}/versions?api-version=2025-11-15-preview"
    payload = {
        "definition": {
            "kind": "prompt",
            "model": model,
            "instructions": (
                "あなたは Teams から Microsoft Foundry OBO 経由で呼び出される業務アシスタントです。"
                "日本語で簡潔かつ丁寧に回答してください。"
                "計算・データ分析・Pythonコード実行が必要な質問では、必ず code_interpreter ツールを使用して正確な結果を算出してください。"
            ),
            "tools": [
                {
                    "type": "code_interpreter",
                    "container": {"type": "auto"},
                }
            ],
        }
    }

    req = urllib.request.Request(
        url=url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"Failed to create Foundry Agent ({exc.code}): {body}", file=sys.stderr)
        raise


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Create a Foundry Agent with Code Interpreter tool.")
    parser.add_argument("--project-endpoint", required=True, help="Foundry Project endpoint URL")
    parser.add_argument("--agent-name", default="teams-obo-agent", help="Agent name")
    parser.add_argument("--model", default="gpt-4.1", help="Model deployment name")
    args = parser.parse_args()

    agent = create_agent(args.project_endpoint, args.agent_name, args.model)
    print(json.dumps(agent, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
