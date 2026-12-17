"""Time scope must not depend on the subject or on how the user lists questions."""
from unittest import TestCase

from intent import clip_for


class TestScope(TestCase):
    def test_numbered_questions_share_one_explicit_window(self):
        for q, expected in [
            ("请看前 15 秒：\n1. 开场是什么？\n2. 先出现什么？之后有什么变化？\n"
             "3. 只看前15秒，快到片段结尾时是什么颜色？", (0, 15, None)),
            ("前3.5秒：\n  1、谁先动？\n  2）片段的结尾有几人？", (0, 3.5, None)),
            ("First 6 seconds:\n1. Who appears?\n2) What changes?", (0, 6, None)),
            ("8.2–9.3秒：\n1. 有几次变化？", (8.2, 9.3, None)),
            ("前5秒整体构图如何？", (0, 5, None)),
            ("1. 第38秒看到了什么？", (36, 40, 38)),
        ]:
            with self.subTest(question=q):
                self.assertEqual(clip_for(q), expected)

    def test_multiple_or_unbounded_requests_keep_the_timeline(self):
        for q in ("这个视频讲了什么", "反推这个视频的提示词", "前15秒之后是什么？",
                  "前5秒：\n1. 出现什么？\n2. 片尾出现什么？", "前5秒和前15秒对比",
                  "前5秒：\n1. 谁先动？\n2. 第25秒谁还在？", "前5秒和最后一幕一样吗？",
                  "前15秒跟最后一幕的区别", "前5秒以及末尾", "前5秒？之后呢？", "前5秒开场是什么？之后还有什么？",
                  "1. 开头如何？\n2. 总结视频", "前5秒和整体对比",
                  "请看前5秒和完整视频的结尾", "前15秒，之后又发生了什么？"):
            with self.subTest(question=q):
                self.assertIsNone(clip_for(q))
