"""Conservative DeepSeek Flash spending bound, in micro-yuan."""

from decimal import Decimal

CONTEXT = 1_048_576
INPUT = 2
OUTPUT = 8
MICROS = 1_000_000


class FlashBudget:
    def __init__(self, yuan: Decimal):
        self.limit = int(yuan * MICROS)
        self.spent = 0

    def can_request(self, max_tokens: int) -> bool:
        return self.spent + INPUT * CONTEXT + OUTPUT * max_tokens <= self.limit

    def charge(self, usage: dict, total: int) -> dict:
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        if (type(prompt) is int and type(completion) is int
                and min(prompt, completion) >= 0 and prompt + completion == total):
            charge = INPUT * prompt + OUTPUT * completion
        else:
            charge = OUTPUT * total
        self.spent += charge
        keys = ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens")
        recorded = {key: usage[key] for key in keys if type(usage.get(key)) is int}
        details = usage.get("completion_tokens_details")
        if isinstance(details, dict) and type(details.get("reasoning_tokens")) is int:
            recorded["reasoning_tokens"] = details["reasoning_tokens"]
        return {"usage": recorded, "cost_upper_yuan": charge / MICROS}
