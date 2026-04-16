import asyncio
import heapq
import logging

logger = logging.getLogger(__name__)

# Priority constants
HIGH_PRIORITY = 0   # Manual user commands
LOW_PRIORITY = 1    # Auto-scan tasks


class PriorityTask:
    def __init__(self, priority, drama_id, title, chat_id, ep_count=0, coro_factory=None):
        self.priority = priority
        self.drama_id = drama_id
        self.title = title
        self.chat_id = chat_id
        self.ep_count = ep_count
        self.coro_factory = coro_factory   # callable that returns a coroutine

    def __lt__(self, other):
        return self.priority < other.priority


class TaskQueue:
    def __init__(self, max_workers=3):
        self._queue = []
        self._lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(max_workers)
        self._active_ids: set = set()
        self._pending_ids: set = set()
        self._active_count = 0
        self._pending_count = 0

    @property
    def active_count(self):
        return self._active_count

    @property
    def pending_count(self):
        return self._pending_count

    def is_queued(self, drama_id):
        return drama_id in self._active_ids or drama_id in self._pending_ids

    async def put(self, task: PriorityTask):
        async with self._lock:
            if task.drama_id in self._active_ids or task.drama_id in self._pending_ids:
                logger.warning(f"Drama {task.drama_id} already in queue. Skipping.")
                return False
            heapq.heappush(self._queue, task)
            self._pending_ids.add(task.drama_id)
            self._pending_count += 1
            logger.info(f"Task queued: [{task.title}] priority={task.priority}")
            return True

    async def _get(self):
        async with self._lock:
            if not self._queue:
                return None
            task = heapq.heappop(self._queue)
            self._pending_ids.discard(task.drama_id)
            self._active_ids.add(task.drama_id)
            self._pending_count -= 1
            self._active_count += 1
            return task

    async def _release(self, drama_id):
        self._active_ids.discard(drama_id)
        self._active_count -= 1

    async def worker(self):
        """Start consuming tasks from the queue."""
        while True:
            task = await self._get()
            if task is None:
                await asyncio.sleep(2)
                continue

            async with self._semaphore:
                try:
                    logger.info(f"Starting task: {task.title}")
                    if task.coro_factory:
                        await task.coro_factory(task)
                except Exception as e:
                    logger.error(f"Task [{task.title}] failed: {e}", exc_info=True)
                finally:
                    await self._release(task.drama_id)

    async def start(self, num_workers=3):
        """Spawn background workers."""
        for _ in range(num_workers):
            asyncio.create_task(self.worker())
        logger.info(f"TaskQueue started with {num_workers} workers.")
