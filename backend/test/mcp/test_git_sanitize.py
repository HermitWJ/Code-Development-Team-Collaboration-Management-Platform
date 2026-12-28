"""Git 文本清洗规则的单元测试。"""

from django.test import TestCase, override_settings
from apps.code import git_ops
from .base import McpBaseTest


class GitTextSanitizeTests(TestCase):
    def test_sanitize_git_text_hides_credentials_and_paths(self):
        raw = (
            "fatal: unable to access "
            "'https://bob:token123@github.com/acme/repo.git/': "
            "C:\\mirror\\team1-demo.git push declined"
        )
        clean = git_ops.sanitize_git_text(raw)
        self.assertNotIn("token123", clean)
        self.assertNotIn("bob", clean)
        self.assertNotIn("C:\\mirror", clean)
        self.assertIn("<path>", clean)

    def test_sanitize_git_text_masks_credentials(self):
        clean = git_ops.sanitize_git_text(
            "remote: Invalid username or password for "
            "https://alice:secret@example.com/acme/repo.git"
        )
        self.assertNotIn("alice", clean)
        self.assertNotIn("secret", clean)
        self.assertIn("<url>", clean)
