"""Write batcher — accumulates records and flushes at threshold.

Records are accumulated in an in-memory buffer. The buffer flushes when
either 500 records are accumulated or 200ms have elapsed since the last
flush, whichever comes first. Each flush issues a single multi-row INSERT
or PostgreSQL COPY command.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid

import structlog

from core.models.unified_record import UnifiedLogRecord

logger = structlog.get_logger(__name__)


class WriteBatcher:
    """Accumulates records and flushes at count or time threshold."""

    def __init__(self, max_records: int = 500, flush_interval_ms: int = 200) -> None:
        self._max_records = max_records
        self._flush_interval_s = flush_interval_ms / 1000.0
        self._buffer: list[UnifiedLogRecord] = []
        self._lock = asyncio.Lock()
        self._flush_task: asyncio.Task[None] | None = None
        self._running = False

    @property
    def buffer_size(self) -> int:
        return len(self._buffer)

    @property
    def is_running(self) -> bool:
        return self._running

    async def add(self, records: list[UnifiedLogRecord]) -> None:
        """Add records to the buffer. Triggers flush if threshold reached."""
        async with self._lock:
            self._buffer.extend(records)
            if len(self._buffer) >= self._max_records:
                await self._do_flush()

    async def flush(self) -> int:
        """Force flush the current buffer. Returns count of flushed records."""
        async with self._lock:
            return await self._do_flush()

    async def _do_flush(self) -> int:
        """Internal flush — must be called while holding _lock."""
        if not self._buffer:
            return 0

        batch = self._buffer[:]
        self._buffer.clear()
        count = len(batch)

        batch_id = uuid.uuid4().hex[:12]
        logger.info("write_batcher_flush", batch_id=batch_id, record_count=count)

        # TODO: Wire to core.storage.writer.write_batch() in Phase 1B
        raise NotImplementedError("write_batch not yet implemented")

    async def _periodic_flush(self) -> None:
        """Background task that flushes on the time interval."""
        while self._running:
            await asyncio.sleep(self._flush_interval_s)
            if self._buffer:
                await self.flush()

    async def start(self) -> None:
        """Start the periodic flush background task."""
        self._running = True
        self._flush_task = asyncio.create_task(self._periodic_flush())
        logger.info(
            "write_batcher_started",
            max_records=self._max_records,
            flush_interval_ms=int(self._flush_interval_s * 1000),
        )

    async def stop(self) -> None:
        """Stop the batcher and flush any remaining records."""
        self._running = False
        if self._flush_task is not None:
            self._flush_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._flush_task
        if self._buffer:
            try:
                await self.flush()
            except NotImplementedError:
                logger.warning("write_batcher_stop_unflushed", remaining=len(self._buffer))
        logger.info("write_batcher_stopped")
