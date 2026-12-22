import logging
import os

from ..agent_runtime.jobs import parse_worker_streams, run_teaching_worker


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
worker_streams = parse_worker_streams(
    os.getenv("TEACHING_WORKER_STREAMS"),
    os.getenv("TEACHING_WORKER_STREAM"),
)
logger.info("Starting durable 玄甲 global-agent worker streams=%s", ",".join(worker_streams))
run_teaching_worker(streams=worker_streams)
logger.info("Teaching worker stopped")
