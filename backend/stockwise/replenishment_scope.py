"""Replenishment identifier discovery and exact stored-key selection."""
import re
import unicodedata
from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .features import Key


PAIR_SEPARATOR = re.compile(r"\s*[,/|;:·]\s*|\s+[-–—]\s+|\s+")


def normalize_identifier(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def scope_pairs(value: str) -> Iterator[tuple[str, str]]:
    for separator in PAIR_SEPARATOR.finditer(value):
        yield value[:separator.start()], value[separator.end():]


Identifier = Annotated[str, Field(strict=True, min_length=1, max_length=4096)]


class ExactScope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["product", "store", "pair"]
    product: Identifier | None = None
    store: Identifier | None = None

    @model_validator(mode="after")
    def identifier_shape(self):
        if (self.kind == "product" and (not self.product or self.store is not None)
                or self.kind == "store" and (not self.store or self.product is not None)
                or self.kind == "pair" and not self.product
                or any(value is not None and not value.strip() for value in (self.product, self.store))):
            raise ValueError("Enter the exact identifiers required for the selected scope.")
        return self

    def matches(self, key: Key) -> bool:
        if self.kind == "product":
            return key[0] == self.product
        if self.kind == "store":
            return key[1] == self.store
        return key == (self.product, self.store)


def matching_plan_keys(keys: list[Key], scope: str, selection: ExactScope | None = None) -> list[Key]:
    if selection is not None:
        return [key for key in keys if selection.matches(key)]
    raw = scope.strip()
    query = normalize_identifier(raw)
    if not query:
        return keys
    raw_pairs, normalized_pairs = set(scope_pairs(raw)), set(scope_pairs(query))
    literal = {kind: set() for kind in ("product", "store", "pair")}
    discovered = {kind: set() for kind in literal}
    search = []
    for product, store in keys:
        normalized_product = normalize_identifier(product)
        normalized_store = normalize_identifier(store) if store is not None else None
        if product == raw:
            literal["product"].add((product, None))
        if store == raw:
            literal["store"].add((None, store))
        if (product, store) in raw_pairs:
            literal["pair"].add((product, store))
        if normalized_product == query:
            discovered["product"].add((product, None))
        if normalized_store == query:
            discovered["store"].add((None, store))
        if (normalized_product, normalized_store) in normalized_pairs:
            discovered["pair"].add((product, store))
        if query in normalized_product or (normalized_store is not None and query in normalized_store):
            search.append((product, store))
    # Exact spelling breaks a normalization tie within an interpretation.
    choices = [ExactScope(kind=kind, product=product, store=store)
               for kind in literal
               for product, store in sorted(literal[kind] or discovered[kind],
                                            key=lambda pair: (pair[0] or "", pair[1] or ""))]
    if len(choices) > 1:
        pairs_only = all(choice.kind == "pair" for choice in choices)
        raise HTTPException(422, detail={
            "code": "scope_ambiguous",
            "message": ("This scope identifies multiple pairs. Choose an exact scope."
                        if pairs_only else "This search has multiple interpretations. Choose an exact scope."),
            "candidates": [choice.model_dump() for choice in choices[:12]],
            "candidate_count": len(choices),
        })
    return matching_plan_keys(keys, "", choices[0]) if choices else search
