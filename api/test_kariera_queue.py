"""Scheduled failures stay visible without repeating the companion import."""
import uuid
from multiprocessing import Value
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone
from django_q.brokers.orm import ORM
from django_q.conf import Conf
from django_q.models import OrmQ, Task
from django_q.monitor import monitor, save_task
from django_q.queues import Queue
from django_q.signing import SignedPackage
from django_q.tasks import async_task
from django_q.worker import worker

from api.models import Job
from api.tasks import kariera, lesjeudis


class KarieraQueueResultTest(TransactionTestCase):
    def submit(self, import_action=None, companion_error=None):
        with (
            patch.object(kariera, "_import_kariera_jobs", side_effect=import_action) as source,
            patch.object(lesjeudis, "insert_jobs", side_effect=companion_error) as companion,
            patch.object(kariera.logger, "exception"),
        ):
            broker = ORM("kariera-status-test-" + uuid.uuid4().hex)
            task_id = async_task("api.tasks.kariera.insert_jobs", sync=False, save=True, broker=broker)
            queued = OrmQ.objects.get(key=broker.list_key)
            package = SignedPackage.loads(queued.payload)
            package["ack_id"] = queued.pk
            task_queue, result_queue = Queue(), Queue()
            try:
                task_queue.put(package)
                task_queue.put("STOP")
                worker(task_queue, result_queue, Value("f", -1))
                result_queue.put("STOP")
                monitor(result_queue, broker)
            finally:
                for queue in [task_queue, result_queue]:
                    queue.close()
                    queue.join_thread()
            self.assertFalse(OrmQ.objects.filter(pk=queued.pk).exists())
        source.assert_called_once_with()
        companion.assert_called_once_with()
        return Task.objects.get(pk=task_id)

    def test_successful_schedule_is_saved_as_success(self):
        task = self.submit()
        self.assertTrue(task.success)
        self.assertIsNone(task.result)
        self.assertEqual(task.attempt_count, 1)

    def test_failed_kariera_is_saved_as_failure_after_companion_runs(self):
        task = self.submit(kariera.KarieraReadError("source timeout after retries"))
        self.assertFalse(task.success)
        self.assertIn("source timeout after retries", task.result)
        self.assertEqual(task.attempt_count, 1)

    def test_completed_batch_survives_a_later_read_failure(self):
        def partial_import():
            Job.objects.create(
                source=kariera.SOURCE, source_id="completed-batch",
                title="Committed earlier", description="Preserve this completed batch",
            )
            raise kariera.KarieraReadError("next page unavailable")

        task = self.submit(partial_import)
        self.assertFalse(task.success)
        self.assertEqual(Job._base_manager.get(source_id="completed-batch").title, "Committed earlier")

    def test_companion_failure_does_not_hide_original_kariera_failure(self):
        task = self.submit(
            kariera.KarieraReadError("original source failure"),
            RuntimeError("companion failure"),
        )
        self.assertFalse(task.success)
        self.assertIn("original source failure", task.result)

    def test_one_attempt_policy_acknowledges_failure_without_redelivery(self):
        broker = ORM("kariera-failure-test-" + uuid.uuid4().hex)
        ack_id = broker.enqueue("inert isolated-test payload")
        now = timezone.now()
        task_id = uuid.uuid4().hex
        package = {
            "id": task_id, "name": "kariera-ack-test", "func": "api.tasks.kariera.insert_jobs",
            "args": (), "kwargs": {}, "started": now, "stopped": now,
            "success": False, "result": "source timeout", "sync": True,
            "ack_id": ack_id, "ack_failure": False,
        }
        with patch.object(Conf, "MAX_ATTEMPTS", 1), patch.object(Conf, "ACK_FAILURES", False):
            save_task(package, broker)
        self.assertFalse(OrmQ.objects.filter(pk=ack_id).exists())
        self.assertFalse(Task.objects.get(pk=task_id).success)
