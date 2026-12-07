from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class OverrideRule:
    rule_id: str
    scope: str
    layer_id: str
    target_arm: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "scope": self.scope,
            "layer_id": self.layer_id,
            "target_arm": self.target_arm,
        }


@dataclass(frozen=True)
class LayerDirective:
    layer_id: str
    layer_order: int
    salt: str
    forced_arm: str | None
    tripped_arms: list[str] = field(default_factory=list)
    winning_rule_id: str = "HASH_BUCKET_DEFAULT"
    conflict_notes: list[str] = field(default_factory=list)
    # True when the winning rule is a breaker block: the effective arm is the
    # layer baseline and the ledger must account it as a breaker fallback even
    # though ``forced_arm`` is the (non-tripped) baseline arm itself.
    breaker_fallback: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer_id": self.layer_id,
            "layer_order": self.layer_order,
            "salt": self.salt,
            "forced_arm": self.forced_arm,
            "tripped_arms": list(self.tripped_arms),
            "winning_rule_id": self.winning_rule_id,
            "conflict_notes": list(self.conflict_notes),
            "breaker_fallback": self.breaker_fallback,
        }


@dataclass(frozen=True)
class LayerRoutePlan:
    request_id: str
    global_config_hash: str
    cache_epoch: int
    directives: list[LayerDirective] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "global_config_hash": self.global_config_hash,
            "cache_epoch": self.cache_epoch,
            "directives": [d.to_dict() for d in self.directives],
        }
