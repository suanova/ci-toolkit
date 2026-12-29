import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pr_bot.commands import Command, parse_commands


class CommandParserTests(unittest.TestCase):
    def test_multiple_commands_and_variants(self):
        body = """
/lgtm no-issue
/approve
/hold
/cc @Alice @bob
/assign carol
"""
        self.assertEqual(
            parse_commands(body),
            [
                Command("lgtm", "no-issue"),
                Command("approve", ""),
                Command("hold"),
                Command("cc", "alice"),
                Command("cc", "bob"),
                Command("assign", "carol"),
            ],
        )

    def test_cancel_variants_and_case(self):
        self.assertEqual(
            parse_commands(
                "/LGTM CANCEL\n/remove-lgtm\n/approve cancel\n/remove-approve\n"
                "/hold cancel\n/unhold\n/remove-hold\n"
            ),
            [
                Command("lgtm-cancel"),
                Command("lgtm-cancel"),
                Command("approve-cancel"),
                Command("approve-cancel"),
                Command("unhold"),
                Command("unhold"),
                Command("unhold"),
            ],
        )

    def test_ignores_code_fences_and_quotes(self):
        body = """```yaml
/lgtm
```
> /approve
please /hold
/lgtm
"""
        self.assertEqual(parse_commands(body), [Command("lgtm", "")])

    def test_ignores_unknown_and_empty(self):
        self.assertEqual(parse_commands(""), [])
        self.assertEqual(parse_commands("/unknown foo\n/lgtm extra"), [])


class CommandFenceTests(unittest.TestCase):
    def test_four_backtick_fence_wraps_inner_three_backtick_block(self):
        body = "````markdown\n```\n/lgtm\n```\n````\n"
        self.assertEqual(parse_commands(body), [])


class CcProseTests(unittest.TestCase):
    def test_mentions_ignore_trailing_prose(self):
        self.assertEqual(
            parse_commands("/cc @user1 @user2 please take a look, thx."),
            [Command("cc", "user1"), Command("cc", "user2")],
        )

    def test_mention_boundaries(self):
        self.assertEqual(parse_commands("/cc @org/team"), [])
        self.assertEqual(parse_commands("/cc @foo_bar"), [])
        self.assertEqual(
            parse_commands("/cc @alice, @bob。"), [Command("cc", "alice"), Command("cc", "bob")]
        )

    def test_assign_prose(self):
        self.assertEqual(
            parse_commands("/assign @carol please help"),
            [Command("assign", "carol")],
        )


if __name__ == "__main__":
    unittest.main()
