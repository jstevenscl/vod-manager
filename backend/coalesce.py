"""Share one expensive computation between requests that arrive together."""

import asyncio
import weakref


class Coalescer:
    """At most one build runs at a time, and callers that queued behind it share the next one.

    A caller only accepts a result whose build started after the caller arrived,
    so a request made after a change never receives the answer from before it.
    """

    def __init__(self, build):
        self._build = build
        self._loops: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()

    async def get(self):
        loop = asyncio.get_running_loop()
        state = self._loops.get(loop)
        if state is None:
            state = self._loops[loop] = {"lock": asyncio.Lock(), "arrived": 0, "covers": 0, "result": None}
        state["arrived"] += 1
        ticket = state["arrived"]
        async with state["lock"]:
            if state["covers"] < ticket:
                covers = state["arrived"]
                state["result"] = await self._build()
                state["covers"] = covers
            return state["result"]
