import os
import unittest
from unittest.mock import patch
from research_jobs import ParseJobs

class QueueTests(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, {'RESEARCH_MAX_QUEUED_JOBS':'20'}):
            self.jobs=ParseJobs()
    def tearDown(self):
        for job in list(self.jobs.jobs.values()):
            if job.expiry: job.expiry.cancel()
            job.directory.cleanup()
    def test_fifo_capacity_and_isolation(self):
        j=self.jobs
        with patch.object(j,'_launch_locked') as launch:
            active=j.reserve('upload');j.start(active)
            waiting=[j.reserve('structure') for _ in range(20)]
            self.assertTrue(all(waiting));self.assertIsNone(j.reserve('upload'))
            for job in reversed(waiting):j.start(job)
            self.assertEqual(j.snapshot(waiting[2])['queue_position'],3)
            self.assertIsNone(j.get(waiting[0].id,'wrong'))
            self.assertIs(j.get(waiting[0].id,waiting[0].token),waiting[0])
            j.cancel_job(waiting[1]);self.assertEqual(j.snapshot(waiting[2])['queue_position'],2)
            j.abandon(active);self.assertIs(j.active,waiting[0])
            j.abandon(waiting[0]);self.assertIs(j.active,waiting[2])
            self.assertEqual(launch.call_count,3)
    def test_foreground_and_expiry(self):
        j=self.jobs
        with patch.object(j,'_launch_locked'):
            self.assertTrue(j.start_foreground());a=j.reserve('upload');b=j.reserve('upload');j.start(a);j.start(b)
            j._expire_waiting(a);self.assertEqual(a.error_code,'queue_expired')
            j.release_foreground();self.assertIs(j.active,b)
