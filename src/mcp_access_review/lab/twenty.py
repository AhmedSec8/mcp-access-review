"""Minimal Twenty client for setting up the lab.

The API key command inside the Twenty image only works in development mode,
so workspaces and keys are created through Twenty's GraphQL API on /metadata:
signUp -> signUpInNewWorkspace -> getAuthTokensFromLoginToken ->
activateWorkspace -> createApiKey -> generateApiKeyToken.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx2

BASE_URL = "http://localhost:3000"
KEY_EXPIRY = "2099-12-31T00:00:00Z"


class TwentyError(RuntimeError):
    pass


@dataclass
class Workspace:
    id: str
    name: str
    subdomain_url: str
    api_key: str
    access_token: str


def _gql(path: str, query: str, variables: dict[str, Any] | None = None, token: str | None = None) -> dict[str, Any]:
    headers = {"content-type": "application/json"}
    if token:
        headers["authorization"] = f"Bearer {token}"
    r = httpx2.post(BASE_URL + path, json={"query": query, "variables": variables or {}}, headers=headers, timeout=180)
    body = r.json()
    if body.get("errors"):
        raise TwentyError(f"{path}: {body['errors'][0].get('message')}")
    return body["data"]


def sign_up(email: str, password: str) -> str:
    data = _gql(
        "/metadata",
        "mutation($e:String!,$p:String!){ signUp(email:$e,password:$p){ tokens{ accessOrWorkspaceAgnosticToken{ token } } } }",
        {"e": email, "p": password},
    )
    return data["signUp"]["tokens"]["accessOrWorkspaceAgnosticToken"]["token"]


def sign_in(email: str, password: str) -> str:
    data = _gql(
        "/metadata",
        "mutation($e:String!,$p:String!){ signIn(email:$e,password:$p){ tokens{ accessOrWorkspaceAgnosticToken{ token } } } }",
        {"e": email, "p": password},
    )
    return data["signIn"]["tokens"]["accessOrWorkspaceAgnosticToken"]["token"]


def create_workspace(user_token: str, name: str, subdomain: str) -> Workspace:
    data = _gql(
        "/metadata",
        "mutation($n:String,$s:String){ signUpInNewWorkspace(input:{displayName:$n, subdomain:$s}){"
        " loginToken{ token } workspace{ id workspaceUrls{ subdomainUrl } } } }",
        {"n": name, "s": subdomain},
        token=user_token,
    )["signUpInNewWorkspace"]
    url = data["workspace"]["workspaceUrls"]["subdomainUrl"].rstrip("/")
    tokens = _gql(
        "/metadata",
        "mutation($t:String!,$o:String!){ getAuthTokensFromLoginToken(loginToken:$t, origin:$o){"
        " tokens{ accessOrWorkspaceAgnosticToken{ token } } } }",
        {"t": data["loginToken"]["token"], "o": url},
    )
    access = tokens["getAuthTokensFromLoginToken"]["tokens"]["accessOrWorkspaceAgnosticToken"]["token"]
    _gql("/metadata", 'mutation{ activateWorkspace(data:{displayName:"lab"}){ id } }', token=access)
    roles = {r["label"]: r["id"] for r in _gql("/metadata", "{ getRoles { id label } }", token=access)["getRoles"]}
    # A new workspace only lets API keys use the Admin role until a custom role exists.
    key = create_api_key(access, "assistant-default", roles["Admin"])
    return Workspace(id=data["workspace"]["id"], name=name, subdomain_url=url, api_key=key, access_token=access)


def create_api_key(access_token: str, name: str, role_id: str) -> str:
    key_id = _gql(
        "/metadata",
        "mutation($i:CreateApiKeyInput!){ createApiKey(input:$i){ id } }",
        {"i": {"name": name, "expiresAt": KEY_EXPIRY, "roleId": role_id}},
        token=access_token,
    )["createApiKey"]["id"]
    return _gql(
        "/metadata",
        "mutation($k:UUID!,$e:String!){ generateApiKeyToken(apiKeyId:$k, expiresAt:$e){ token } }",
        {"k": key_id, "e": KEY_EXPIRY},
        token=access_token,
    )["generateApiKeyToken"]["token"]


class Rest:
    def __init__(self, api_key: str) -> None:
        self._client = httpx2.Client(
            base_url=BASE_URL + "/rest", headers={"authorization": f"Bearer {api_key}"}, timeout=120
        )

    def request(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        r = self._client.request(method, path, json=body)
        return r.status_code, (r.json() if r.content else None)

    def list(self, plural: str) -> list[dict[str, Any]]:
        status, body = self.request("GET", f"/{plural}?limit=200")
        if status != 200:
            raise TwentyError(f"GET /{plural}: {status} {body}")
        return body["data"][plural]

    def create(self, plural: str, singular: str, record: dict[str, Any]) -> str:
        status, body = self.request("POST", f"/{plural}", record)
        if status not in (200, 201):
            raise TwentyError(f"POST /{plural}: {status} {body}")
        return body["data"][f"create{singular}"]["id"]

    def destroy(self, plural: str, record_id: str) -> None:
        # Without soft_delete=true, Twenty's REST DELETE removes the record for good.
        status, body = self.request("DELETE", f"/{plural}/{record_id}")
        if status != 200:
            raise TwentyError(f"DELETE /{plural}/{record_id}: {status} {body}")

    def close(self) -> None:
        self._client.close()
