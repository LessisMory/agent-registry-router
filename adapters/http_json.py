import requests

from adapters.base import BaseAdapter


class HttpJsonAdapter(BaseAdapter):
    name = "http-json"

    def invoke(self, record, query, caller_role=None):
        binding = record["binding"]

        payload = {
            "query": query,
        }

        if caller_role:
            payload["user_role"] = caller_role

        response = requests.post(
            binding["endpoint"],
            json=payload,
            timeout=30,
        )

        response.raise_for_status()

        data = response.json()

        if isinstance(data, dict) and "response" in data:
            return data["response"]

        return data