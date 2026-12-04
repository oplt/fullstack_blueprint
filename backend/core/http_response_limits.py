"""Streaming byte and JSON-work budgets applied before protocol SDK parsing."""

from collections.abc import AsyncIterator

import httpx

MAX_JSON_DEPTH = 64
MAX_JSON_ELEMENTS = 10_000


class ResponseBudget:
    def __init__(self, maximum: int):
        self.remaining = maximum

    def consume(self, size: int) -> None:
        self.remaining -= size
        if self.remaining < 0:
            raise ValueError("External operation exceeds aggregate byte limit")


class BoundedResponseStream(httpx.AsyncByteStream):
    def __init__(
        self, stream: httpx.AsyncByteStream, maximum: int, budget: ResponseBudget | None = None
    ):
        self.stream = stream
        self.maximum = maximum
        self.budget = budget
        self.total = self.depth = self.elements = 0
        self.quoted = self.escaped = False

    def inspect(self, chunk: bytes) -> None:
        if self.budget is not None:
            self.budget.consume(len(chunk))
        self.total += len(chunk)
        if self.total > self.maximum:
            raise ValueError("External response exceeds byte limit")
        for value in chunk:
            self.character(value)
            if self.depth > MAX_JSON_DEPTH or self.elements > MAX_JSON_ELEMENTS:
                raise ValueError("External response exceeds JSON work limit")

    def character(self, value: int) -> None:
        if self.quoted:
            self.string_character(value)
        elif value == ord('"'):
            self.quoted = True
        elif value in (ord("{"), ord("[")):
            self.depth += 1
            self.elements += 1
        elif value in (ord("}"), ord("]")):
            self.depth = max(0, self.depth - 1)
        elif value == ord(","):
            self.elements += 1

    def string_character(self, value: int) -> None:
        if self.escaped:
            self.escaped = False
        elif value == ord("\\"):
            self.escaped = True
        elif value == ord('"'):
            self.quoted = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self.stream:
                self.inspect(chunk)
                yield chunk
        finally:
            await self.aclose()

    async def aclose(self) -> None:
        await self.stream.aclose()
