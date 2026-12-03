import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.error import HTTPError
from email.message import Message
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('slack_reply', Path(__file__).resolve().parents[1] / 'scripts/slack-reply.py')
reply = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reply)
CONFIG = {'displayName': '🤖 Example', 'agentId': 'A1', 'teamId': 'T1'}
EVENT = {'teamId': 'T1', 'channelId': 'C1', 'threadTs': '100.000001'}


class StartReactionTests(unittest.TestCase):
    config = {'teamId': 'T1', 'startReaction': {'name': 'eyes', 'userId': 'U1', 'tokenEnv': 'SLACK_USER_TOKEN'}}
    envelope = {'eventPayload': {'teamId': 'T1', 'channelId': 'C1', 'messageTs': '2.000001', 'threadTs': '1.000001'}}

    def message(self, users):
        return {'ok': True, 'type': 'message', 'channel': 'C1', 'message': {
            'ts': '2.000001', 'reactions': [{'name': 'eyes', 'users': users, 'count': len(users)},
                                         {'name': 'heart', 'users': ['U1'], 'count': 1}]}}

    def run_cleanup(self, replies, dry_run=False):
        with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'test'}), patch.object(reply, 'slack_call', side_effect=replies) as call:
            result = reply.clear_start_reaction(self.config, self.envelope, dry_run)
        return result, call

    def test_removes_only_configured_actor_emoji_on_current_message_and_verifies(self):
        result, call = self.run_cleanup([{'user_id': 'U1', 'team_id': 'T1'}, self.message(['U1', 'U2']), {'ok': True}, self.message(['U2'])])
        self.assertEqual(result, {'ok': True, 'action': 'removed'})
        self.assertEqual([c.args[1] for c in call.call_args_list], ['auth.test', 'reactions.get', 'reactions.remove', 'reactions.get'])
        self.assertEqual(call.call_args_list[2].kwargs['payload'], {'channel': 'C1', 'timestamp': '2.000001', 'name': 'eyes'})

    def test_wrong_actor_prevents_read_and_remove(self):
        with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'test'}), patch.object(reply, 'slack_call', return_value={'user_id': 'U2', 'team_id': 'T1'}) as call:
            with self.assertRaisesRegex(ValueError, 'reaction_actor_mismatch'):
                reply.clear_start_reaction(self.config, self.envelope)
            self.assertEqual(call.call_count, 1)

    def test_already_absent_and_dry_run_make_no_writes(self):
        for users, dry_run, action in [(['U2'], False, 'already_absent'), (['U1'], True, 'would_remove')]:
            result, call = self.run_cleanup([{'user_id': 'U1', 'team_id': 'T1'}, self.message(users)], dry_run)
            self.assertEqual(result['action'], action)
            self.assertEqual(call.call_count, 2)

    def test_uncertain_remove_reads_back_without_repeating_write(self):
        result, call = self.run_cleanup([{'user_id': 'U1', 'team_id': 'T1'}, self.message(['U1']), TimeoutError(), self.message([])])
        self.assertEqual(result['action'], 'removed')
        self.assertEqual(sum(c.args[1] == 'reactions.remove' for c in call.call_args_list), 1)

    def test_still_present_after_remove_is_not_success(self):
        with self.assertRaisesRegex(ValueError, 'reaction_cleanup_unverified'):
            self.run_cleanup([{'user_id': 'U1', 'team_id': 'T1'}, self.message(['U1']), {'ok': True}, self.message(['U1'])])

    def test_other_message_or_channel_cannot_be_cleaned(self):
        for key in ['ts', 'channel']:
            data = self.message(['U1'])
            if key == 'ts': data['message']['ts'] = '1.000001'
            else: data['channel'] = 'C2'
            with self.assertRaisesRegex(ValueError, 'reaction_message_mismatch'):
                self.run_cleanup([{'user_id': 'U1', 'team_id': 'T1'}, data])

    def test_missing_config_or_cross_team_source_never_calls_slack(self):
        for config, envelope, code in [({}, self.envelope, 'invalid_start_reaction_config'),
                (self.config, {'eventPayload': {**self.envelope['eventPayload'], 'teamId': 'T2'}}, 'invalid_reaction_source')]:
            with patch.object(reply, 'slack_call') as call, self.assertRaisesRegex(ValueError, code):
                reply.clear_start_reaction(config, envelope)
            call.assert_not_called()


class QueuedReactionTests(unittest.TestCase):
    config = {'teamId': 'T1', 'queuedReaction': {'name': 'hourglass_flowing_sand', 'userId': 'U1', 'tokenEnv': 'SLACK_USER_TOKEN'}}
    envelope = {'eventPayload': {'teamId': 'T1', 'channelId': 'C1', 'messageTs': '2.000001', 'threadTs': '1.000001'}}

    def message(self, present):
        reactions = [{'name': 'hourglass_flowing_sand', 'users': ['U1'], 'count': 1}] if present else []
        return {'ok': True, 'channel': 'C1', 'message': {'ts': '2.000001', 'reactions': reactions}}

    def test_removes_the_queued_marker_from_the_trigger_message(self):
        replies = [{'ok': True, 'user_id': 'U1', 'team_id': 'T1'}, self.message(True), {'ok': True}, self.message(False)]
        with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'test'}), patch.object(reply, 'slack_call', side_effect=replies) as call:
            self.assertEqual(reply.clear_queued_reaction(self.config, self.envelope), 'removed')
        self.assertEqual(call.call_args_list[2].args[1], 'reactions.remove')
        self.assertEqual(call.call_args_list[2].kwargs['payload']['name'], 'hourglass_flowing_sand')

    def test_unconfigured_or_failing_cleanup_never_raises(self):
        self.assertEqual(reply.clear_queued_reaction({'teamId': 'T1'}, self.envelope), 'disabled')
        with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'test'}), patch.object(reply, 'slack_call', side_effect=ValueError('slack_lookup_failed')):
            self.assertEqual(reply.clear_queued_reaction(self.config, self.envelope), 'unavailable')


class WakeupDeliveryTests(unittest.TestCase):
    config = {'workspaceId': 'W1', 'projectId': 'P1', 'agentId': 'A1'}
    run_id = '11111111-1111-4111-8111-111111111111'

    def source(self, run_changes=None, rule_changes=None, comment_id='C1'):
        run = {'id': self.run_id, 'issue_id': 'I1', 'workspace_id': 'W1', 'status': 'running',
               'agent_id': 'A1', 'wakeup_id': 'WUP1', 'trigger_comment_id': 'C1', **(run_changes or {})}
        rule = {'id': 'WUP1', 'issue_id': 'I1', 'workspace_id': 'W1', 'agent_id': 'A1',
                'kind': 'cron', 'parent_comment_id': 'C1', **(rule_changes or {})}
        with patch.object(reply, 'multica_json', side_effect=[[run], rule]), patch.object(reply, 'read_reply_source', return_value=({'eventPayload': EVENT}, 'relay')) as read:
            result = reply.read_wakeup_source(self.config, 'I1', comment_id, self.run_id)
            read.assert_called_once_with(self.config, 'I1', 'C1', reply.subprocess.run)
            return result

    def test_scheduled_occurrence_keeps_route_but_has_its_own_stable_delivery_identity(self):
        envelope, comment_id, occurrence = self.source()
        self.assertEqual(envelope['eventPayload'], EVENT)
        self.assertEqual(comment_id, 'C1')
        original = reply.delivery_identity(self.config, 'I1', 'C1')
        scheduled = reply.delivery_identity(self.config, 'I1', 'C1', occurrence)
        self.assertNotEqual(original, scheduled)
        self.assertEqual(scheduled, reply.delivery_identity(self.config, 'I1', 'C1', occurrence))
        self.assertNotEqual(scheduled, reply.delivery_identity(self.config, 'I1', 'C1', occurrence + '-next'))

    def test_manual_or_completed_or_foreign_run_cannot_get_a_new_delivery_identity(self):
        for changes in [{'wakeup_id': None}, {'status': 'completed'}, {'issue_id': 'I2'}, {'workspace_id': 'W2'}]:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'invalid_wakeup_run'):
                self.source(run_changes=changes)

    def test_rule_and_source_must_match_the_actual_run(self):
        for changes in [{'agent_id': 'A2'}, {'parent_comment_id': 'OTHER'}, {'kind': 'event'}, {'issue_id': 'I2'}]:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'invalid_wakeup_source'):
                self.source(rule_changes=changes)
        with self.assertRaisesRegex(ValueError, 'wakeup_comment_mismatch'):
            self.source(comment_id='OTHER')


class SessionStatusTests(unittest.TestCase):
    config = {'teamId': 'T1', 'sessionStatus': {'userId': 'U1', 'tokenEnv': 'SLACK_BOT_TOKEN'}}
    envelope = {'eventPayload': EVENT}

    def test_completed_reply_clears_own_session_using_bot_identity(self):
        with patch.dict(os.environ, {'SLACK_BOT_TOKEN': 'test', 'MULTICA_TASK_ID': 'R1'}), \
                patch.object(reply, 'multica_json', return_value=[{'id': 'R1', 'status': 'running'}]), \
                patch.object(reply, 'slack_call', side_effect=[{'team_id': 'T1', 'user_id': 'U1'}, {'ok': True}]) as call:
            self.assertEqual(reply.update_session_status(self.config, self.envelope, 'I1', 'active'), 'active')
            self.assertEqual(call.call_args_list[-1].kwargs['payload'], {'channel_id': 'C1', 'thread_ts': '100.000001', 'status': 'active'})

    def test_older_run_does_not_clear_a_newer_active_run(self):
        with patch.dict(os.environ, {'SLACK_BOT_TOKEN': 'test', 'MULTICA_TASK_ID': 'R1'}), \
                patch.object(reply, 'multica_json', return_value=[{'id': 'R1', 'status': 'running'}, {'id': 'R2', 'status': 'queued'}]), \
                patch.object(reply, 'slack_call') as call:
            self.assertEqual(reply.update_session_status(self.config, self.envelope, 'I1', 'active'), 'other_run_active')
            call.assert_not_called()

    def test_presentation_failure_does_not_turn_sent_reply_into_a_send_retry(self):
        with patch.dict(os.environ, {'SLACK_BOT_TOKEN': 'test'}), patch.object(reply, 'slack_call', side_effect=TimeoutError()):
            self.assertEqual(reply.update_session_status(self.config, self.envelope, 'I1', 'processing'), 'unavailable')


class ReplyTests(unittest.TestCase):
    def test_renders_verified_run_statistics_and_github_association(self):
        context = {'version': 1, 'issue_id': 'I1', 'run_id': 'R1', 'issue_identifier': 'DEMO-12', 'issue_url': 'https://multica.example/demo/issues/I1', 'statistics': {
            'duration_seconds': 187, 'model': 'gpt-6-astra', 'model_source': 'agent_config',
            'tools': 18, 'skills': 1}}
        github = {'version': 1, 'pullRequests': [{
            'repository': 'example/app', 'branch': 'feature/calendar',
            'number': 123, 'url': 'https://github.com/example/app/pull/123'}]}
        cfg = {**CONFIG, 'footerStats': ['time', 'model', 'tools', 'skills']}
        with tempfile.TemporaryDirectory() as directory:
            run_path, github_path = Path(directory) / 'run.json', Path(directory) / 'github.json'
            run_path.write_text(json.dumps(context)); github_path.write_text(json.dumps(github))
            run_ctx = reply.parse_run_context(run_path, 'I1', 'R1')
            rows = reply.github_footers(github_path, cfg)
        result = reply.render_reply(cfg, {'eventPayload': EVENT}, 'approved', github_rows=rows, run_context=run_ctx)
        self.assertEqual(result['blocks'][-2]['elements'][0]['text'],
                         '🔗 app <https://github.com/example/app/pull/123|#123>')
        self.assertEqual(result['blocks'][-1]['elements'][0]['text'],
                         '🤖 Example · 3m 07s · gpt-6-astra · 18 tools · 1 skills · <https://multica.example/demo/issues/I1|DEMO-12>')
        self.assertIn('#123', result['text'])

    def test_footer_stats_limits_rendered_statistics(self):
        context = {'version': 1, 'issue_id': 'I1', 'run_id': 'R1', 'statistics': {
            'duration_seconds': 187, 'model': 'gpt-6-astra', 'model_source': 'agent_config',
            'tools': 18, 'skills': 1}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'run.json'
            path.write_text(json.dumps(context))
            ctx = reply.parse_run_context(path, 'I1', 'R1')
        self.assertEqual(reply.render_footer(CONFIG, {'eventPayload': EVENT}, ctx), '🤖 Example · 3m 07s')
        self.assertEqual(
            reply.render_footer({**CONFIG, 'footerStats': ['time', 'model']}, {'eventPayload': EVENT}, ctx),
            '🤖 Example · 3m 07s · gpt-6-astra',
        )
        with self.assertRaisesRegex(ValueError, 'invalid_footer_stats'):
            reply.render_footer({**CONFIG, 'footerStats': ['cost']}, {'eventPayload': EVENT}, ctx)

    def test_default_notes_is_independent_of_model_display(self):
        context = {'version': 1, 'issue_id': 'I1', 'run_id': 'R1', 'statistics': {
            'duration_seconds': 90, 'model': 'group/smart-router', 'model_source': 'agent_config',
            'service_tier': 'priority', 'service_tier_source': 'agent_config'}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'run.json'
            path.write_text(json.dumps(context))
            ctx = reply.parse_run_context(path, 'I1', 'R1')
        self.assertEqual(
            reply.render_footer({**CONFIG, 'defaultNotes': '脑子在线'}, {'eventPayload': EVENT}, ctx),
            '🤖 Example · 1m 30s · 脑子在线',
        )
        pool = ['甲', '乙', '丙']
        first = reply.render_footer({**CONFIG, 'defaultNotes': pool}, {'eventPayload': EVENT}, ctx)
        self.assertIn(first.split(' · ')[-1], pool)
        self.assertEqual(first, reply.render_footer({**CONFIG, 'defaultNotes': pool}, {'eventPayload': EVENT}, ctx))
        self.assertEqual(
            reply.render_footer({**CONFIG, 'footerStats': ['time', 'model']}, {'eventPayload': EVENT}, ctx),
            '🤖 Example · 1m 30s · group/smart-router ⚡ Fast',
        )
        with self.assertRaisesRegex(ValueError, 'invalid_default_notes'):
            reply.render_footer({**CONFIG, 'defaultNotes': '<!here>'}, {'eventPayload': EVENT}, ctx)

    def test_private_icons_and_verified_branch_without_pr_render_once(self):
        config = {**CONFIG, 'icons': {'github': ':custom_github:'}}
        github = {'version': 1, 'pullRequests': [], 'branches': [
            {'repository': 'owner/repo', 'branch': 'feature/a&b'},
            {'repository': 'owner/repo', 'branch': 'feature/a&b'}]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'github.json'
            path.write_text(json.dumps(github))
            rows = reply.github_footers(path, config)
        result = reply.render_reply(config, {'eventPayload': EVENT}, 'branch ready', github_rows=rows)
        self.assertEqual(rows, [':custom_github: repo `feature/a&amp;b`'])
        self.assertIn(rows[0], result['text'])
        self.assertNotIn('#', result['text'])

    def test_foreign_issue_link_is_omitted_without_losing_statistics(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'run.json'
            path.write_text(json.dumps({'version': 1, 'issue_id': 'I1', 'run_id': 'R1',
                'issue_identifier': 'DEMO-12', 'issue_url': 'https://multica.example/demo/issues/OTHER',
                'statistics': {'tools': 2}}))
            ctx = reply.parse_run_context(path, 'I1', 'R1')
        footer = reply.render_footer({**CONFIG, 'footerStats': ['tools']}, {'eventPayload': EVENT}, ctx)
        self.assertEqual(footer, '🤖 Example · 2 tools')

    def test_rejects_unscoped_run_context_and_mismatched_github_link(self):
        with tempfile.TemporaryDirectory() as directory:
            run_path, github_path = Path(directory) / 'run.json', Path(directory) / 'github.json'
            run_path.write_text(json.dumps({'version': 1, 'issue_id': 'other', 'statistics': {}}))
            github_path.write_text(json.dumps({'version': 1, 'pullRequests': [{
                'repository': 'owner/repo', 'branch': 'feature', 'number': 1,
                'url': 'https://github.com/other/repo/pull/1'}]}))
            with self.assertRaisesRegex(ValueError, 'invalid_run_context'):
                reply.parse_run_context(run_path, 'I1')
            run_path.write_text(json.dumps({'version': 1, 'issue_id': 'I1', 'run_id': 'other', 'statistics': {}}))
            with self.assertRaisesRegex(ValueError, 'invalid_run_context'):
                reply.parse_run_context(run_path, 'I1', 'R1')
            with self.assertRaisesRegex(ValueError, 'invalid_github_context'):
                reply.github_footers(github_path)

    def test_always_adds_attribution_even_with_no_model(self):
        result = reply.render_reply(CONFIG, {'eventPayload': EVENT}, 'hello')
        self.assertEqual(result['text'], 'hello\n\n🤖 Example')
        self.assertEqual(result['blocks'][-1], {'type': 'context', 'elements': [{'type': 'mrkdwn', 'text': '🤖 Example'}]})
        self.assertEqual(result['thread_ts'], EVENT['threadTs'])

    def test_display_name_is_the_complete_label(self):
        for label in ('🤖 Relay Assistant', ':wave: Changed', 'Changed'):
            config = {**CONFIG, 'displayName': label}
            result = reply.render_reply(config, {'eventPayload': EVENT}, 'hello')
            self.assertEqual(result['blocks'][-1]['elements'][0]['text'], label)
            self.assertEqual(result['text'], 'hello\n\n' + label)
        config = {**CONFIG, 'displayName': ':wave: Changed'}
        result = reply.render_reply(config, {'eventPayload': EVENT}, ':wave: Changed: hello')
        self.assertEqual(result['blocks'][0]['text'], 'hello')
        result = reply.render_reply({**CONFIG, 'displayName': 'Changed'}, {'eventPayload': EVENT}, 'Changed the plan')
        self.assertEqual(result['blocks'][0]['text'], 'Changed the plan')
        for invalid in (None, '', '   ', 'a' * 65, '<@U123>', '\n'):
            with self.assertRaises(ValueError):
                reply.render_reply({**CONFIG, 'displayName': invalid}, {'eventPayload': EVENT}, 'hello')

    def test_only_valid_snapshot_adds_model_and_fast_when_model_stat_enabled(self):
        snapshot = {'type': 'slack_reply_context', 'source': 'agent_config', 'status': 'available', 'agentId': 'A1', 'model': 'model-test', 'serviceTier': 'priority'}
        envelope = {'eventPayload': EVENT, 'replyContext': snapshot}
        cfg_model = {**CONFIG, 'footerStats': ['time', 'model']}
        self.assertEqual(reply.render_footer(cfg_model, envelope), '🤖 Example · model-test ⚡ Fast')
        # Default footerStats=('time',) never exposes the model snapshot.
        self.assertEqual(reply.render_footer(CONFIG, envelope), '🤖 Example')
        snapshot['serviceTier'] = None
        self.assertNotIn('Fast', reply.render_footer(cfg_model, envelope))
        snapshot['agentId'] = 'wrong'
        self.assertEqual(reply.render_footer(cfg_model, envelope), '🤖 Example')

    def test_legacy_prefix_does_not_duplicate_and_quoted_body_survives(self):
        result = reply.render_reply(CONFIG, {'eventPayload': EVENT}, '🤖 Example：正文里引用 🤖 Example 不应被删除')
        self.assertEqual(result['blocks'][0]['text'], '正文里引用 🤖 Example 不应被删除')
        self.assertEqual(result['blocks'][-1]['elements'][0]['text'], '🤖 Example')

    def test_scope_and_body_limits(self):
        with self.assertRaises(ValueError):
            reply.render_reply(CONFIG, {'eventPayload': {**EVENT, 'teamId': 'other'}}, 'hello')
        with self.assertRaises(ValueError):
            reply.render_reply(CONFIG, {'eventPayload': EVENT}, '')
        result = reply.render_reply(CONFIG, {'eventPayload': EVENT}, 'a' * 13000)
        self.assertTrue(all(block['type'] == 'section' and len(block['text']['text']) <= 3000 for block in result['blocks'][:-1]))

    def test_body_renders_as_one_markdown_block(self):
        body = '**结论**：见 [PR #1](https://github.com/o/r/pull/1)\n\n| a | b |\n|---|---|\n| 1 | 2 |'
        result = reply.render_reply(CONFIG, {'eventPayload': EVENT}, body + 'x' * (12000 - len(body)))
        self.assertEqual(result['blocks'][0], {'type': 'markdown', 'text': body + 'x' * (12000 - len(body))})
        self.assertEqual(result['blocks'][-1]['type'], 'context')

    def test_legacy_and_current_payload_formats(self):
        payload = {'eventPayload': EVENT, 'context': {'selection': {'mode': 'focused'}}}
        raw = json.dumps(payload)
        self.assertEqual(reply.envelope_from_text('<!-- relay-thread:x -->\n' + raw), payload)
        text = '<!-- relay-thread:x -->\n## source\n<!-- relay-payload:v1 -->\n```json\n' + raw + '\n```\n<!-- /relay-payload -->'
        self.assertEqual(reply.envelope_from_text(text), payload)
        with self.assertRaises(ValueError):
            reply.envelope_from_text(text.replace('<!-- /relay-payload -->', ''))

    def test_compact_schema_5_keeps_reply_route_and_footer(self):
        payload = {'schemaVersion': 5, 'eventPayload': EVENT,
                   'context': {'timeline': {'messages': [
                       {'ts': '100.000001', 'authorId': 'U1', 'text': 'hello'}]}}}
        text = '<!-- relay-thread:x -->\n<!-- relay-payload:v1 -->\n```json\n' + json.dumps(payload, separators=(',', ':')) + '\n```\n<!-- /relay-payload -->'
        parsed = reply.envelope_from_text(text)
        rendered = reply.render_reply(CONFIG, parsed, 'result')
        self.assertEqual(rendered['channel'], EVENT['channelId'])
        self.assertEqual(rendered['thread_ts'], EVENT['threadTs'])
        self.assertEqual(rendered['blocks'][-1]['elements'][0]['text'], CONFIG['displayName'])

    def test_main_reads_exact_comment_and_verifies_one_slack_send(self):
        envelope = {'eventPayload': {**EVENT, 'messageTs': '101.000001'}}
        marker_text = '<!-- relay-message:x -->\n' + json.dumps(envelope)
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        commands, posted = [], []

        def runner(command, **_kwargs):
            commands.append(command)
            if command[5:8] == ['issue', 'get', 'I1']:
                body = {'workspace_id': 'W1', 'project_id': 'P1', 'assignee_id': 'A1',
                        'assignee_type': 'agent', 'description': 'unused'}
            else:
                self.assertEqual(command[5:12], ['issue', 'comment', 'list', 'I1', '--thread', 'C1', '--tail'])
                body = [{'id': 'C1', 'content': marker_text}]
            return subprocess.CompletedProcess(command, 0, json.dumps(body), '')

        lookup_count = 0
        def opener(request, timeout=0):
            nonlocal lookup_count
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 20)
            if request.full_url.endswith('/chat.postMessage'):
                posted.append(json.loads(request.data))
                body = {'ok': True, 'channel': 'C1', 'ts': '102.000001'}
            else:
                lookup_count += 1
                messages = ([{'ts': '100.000001'}] if lookup_count == 1 else
                            [{'ts': '102.000001', 'blocks': posted[0]['blocks']}])
                body = {'ok': True, 'messages': messages, 'response_metadata': {'next_cursor': ''}}
            return io.BytesIO(json.dumps(body).encode())

        with tempfile.TemporaryDirectory() as directory:
            config_path, text_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
            config_path.write_text(json.dumps(config)); text_path.write_text('answer')
            output = io.StringIO()
            with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test'}), redirect_stdout(output):
                reply.main(['--config', str(config_path), '--issue-id', 'I1', '--comment-id', 'C1',
                            '--text-file', str(text_path)], opener=opener, runner=runner)
        self.assertEqual(len(posted), 1)
        self.assertTrue(posted[0]['blocks'][-1]['block_id'].startswith('relay-delivery-'))
        self.assertEqual(json.loads(output.getvalue())['duplicate'], False)
        self.assertEqual(len(commands), 2)
        self.assertEqual(lookup_count, 2)

    def test_fresh_send_rejects_missing_exact_thread_before_post(self):
        envelope = {'eventPayload': {**EVENT, 'messageTs': '101.000001'}}
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        calls = []
        def opener(request, timeout=0):
            calls.append((request.get_method(), request.data))
            return io.BytesIO(json.dumps({'ok': True, 'messages': [{'ts': '99.000001'}]}).encode())
        with tempfile.TemporaryDirectory() as directory:
            config_path, text_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
            config_path.write_text(json.dumps(config)); text_path.write_text('answer')
            with patch.object(reply, 'read_source', return_value=envelope), \
                    patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test'}):
                with self.assertRaisesRegex(ValueError, 'slack_thread_not_found'):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1',
                                '--text-file', str(text_path)], opener=opener)
        self.assertEqual(calls, [('GET', None)])

    def test_delivers_only_current_task_attachments_through_slack_skill(self):
        task_id = '11111111-1111-4111-8111-111111111111'
        attachment_id = '22222222-2222-4222-8222-222222222222'
        envelope = {'eventPayload': {**EVENT, 'messageTs': '101.000001'}}
        calls, posted = [], []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            slack_cli = root / 'slack.py'; slack_cli.write_text('# fake')
            config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1',
                      'serverUrl': 'https://multica.test', 'slackCliPath': str(slack_cli)}
            config_path, text_path = root / 'config.json', root / 'body.txt'
            config_path.write_text(json.dumps(config)); text_path.write_text('answer')

            def runner(command, **kwargs):
                calls.append(command)
                if command[0] == 'multica' and command[5:8] == ['issue', 'comment', 'list']:
                    self.assertNotIn('--roots-only', command)
                    self.assertIn('--full', command)
                    body = [
                        {'source_task_id': '33333333-3333-4333-8333-333333333333', 'attachments': [
                            {'id': '44444444-4444-4444-8444-444444444444',
                             'filename': 'stale.xlsx', 'size_bytes': 5}]},
                        {'source_task_id': task_id, 'parent_id': 'trigger-comment', 'attachments': [
                            {'id': attachment_id, 'filename': 'report.xlsx', 'size_bytes': 5}]},
                    ]
                    return subprocess.CompletedProcess(command, 0, json.dumps(body), '')
                if command[0] == 'multica' and command[5:7] == ['attachment', 'download']:
                    output_dir = Path(command[command.index('--output-dir') + 1])
                    (output_dir / 'report.xlsx').write_bytes(b'abcde')
                    return subprocess.CompletedProcess(command, 0, 'downloaded', '')
                if command[:2] == [sys.executable, str(slack_cli)]:
                    self.assertEqual(kwargs['env']['SLACK_SKILL_ALLOWED_CHANNELS'], 'C1')
                    self.assertIn('files_upload', command)
                    self.assertEqual(command[command.index('--as') + 1], 'user')
                    self.assertEqual(command[command.index('--thread-ts') + 1], '100.000001')
                    self.assertEqual(command.count('--file'), 1)
                    self.assertEqual(command.count('--sha256'), 1)
                    body = {'operation_status': 'succeeded', 'uploaded': [{'id': 'F123ABC'}],
                            'actor': {'selected': 'user', 'team_id': 'T1'},
                            'channel': {'id': 'C1'}, 'thread_ts': '100.000001'}
                    return subprocess.CompletedProcess(command, 0, json.dumps(body), '')
                self.fail(f'unexpected command: {command}')

            lookup_count = 0
            def opener(request, timeout=0):
                nonlocal lookup_count
                if request.data is not None:
                    posted.append(json.loads(request.data))
                    return io.BytesIO(json.dumps({'ok': True, 'channel': 'C1', 'ts': '102.000001'}).encode())
                lookup_count += 1
                messages = ([{'ts': '100.000001'}] if 'limit=1' in request.full_url else
                            [{'ts': '102.000001', 'blocks': posted[0]['blocks']}])
                return io.BytesIO(json.dumps({'ok': True, 'messages': messages}).encode())

            output = io.StringIO()
            with patch.object(reply, 'read_source', return_value=envelope), \
                    patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test', 'MULTICA_TASK_ID': task_id}), \
                    redirect_stdout(output):
                reply.main(['--config', str(config_path), '--issue-id', 'I1',
                            '--text-file', str(text_path), '--deliver-task-attachments'],
                           opener=opener, runner=runner)
            report = json.loads(output.getvalue())
            self.assertEqual(report['attachments'],
                             {'duplicate': False, 'count': 1, 'file_ids': ['F123ABC']})
            self.assertEqual(len([call for call in calls if 'files_upload' in call]), 1)

    def test_attachment_attempting_state_never_reuploads(self):
        attachments = [{'id': '22222222-2222-4222-8222-222222222222',
                        'filename': 'report.xlsx', 'size_bytes': 5}]
        envelope = {'eventPayload': EVENT}
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1',
                  'serverUrl': 'https://multica.test', 'slackCliPath': '/unused/slack.py'}
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'; config_path.write_text(json.dumps(config))
            identity = reply.delivery_identity(config, 'I1', None)
            state_path, _ = reply.attachment_delivery_paths(config_path, identity, attachments[0])
            reply.write_delivery_state(state_path, {'version': 1, 'phase': 'attempting',
                                                    'attemptedAt': '100.000001'})
            with self.assertRaisesRegex(ValueError, 'slack_attachment_delivery_unknown'):
                reply.upload_task_attachments(config_path, config, envelope, identity, attachments,
                                              runner=lambda *_args, **_kwargs: self.fail('must not retry'))

    def test_retry_safe_attachment_rejection_clears_intent(self):
        attachments = [{'id': '22222222-2222-4222-8222-222222222222',
                        'filename': 'report.xlsx', 'size_bytes': 5}]
        envelope = {'eventPayload': EVENT}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            slack_cli = root / 'slack.py'; slack_cli.write_text('# fake')
            config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1',
                      'serverUrl': 'https://multica.test', 'slackCliPath': str(slack_cli)}
            config_path = root / 'config.json'; config_path.write_text(json.dumps(config))
            identity = reply.delivery_identity(config, 'I1', None)
            def runner(command, **_kwargs):
                if command[0] == 'multica':
                    output_dir = Path(command[command.index('--output-dir') + 1])
                    (output_dir / 'report.xlsx').write_bytes(b'abcde')
                    return subprocess.CompletedProcess(command, 0, 'downloaded', '')
                failure = {'status': 'failed', 'operation_status': 'failed', 'retry_safe': True,
                           'reason': 'missing_scope'}
                return subprocess.CompletedProcess(command, 4, json.dumps(failure), '')
            with patch.object(reply, 'verify_reply_root'), \
                    self.assertRaisesRegex(ValueError, 'slack_attachment_send_rejected'):
                reply.upload_task_attachments(config_path, config, envelope, identity, attachments,
                                              runner=runner, token='xoxp-test')
            state_path, _ = reply.attachment_delivery_paths(config_path, identity, attachments[0])
            self.assertFalse(state_path.exists())

    def test_sent_body_does_not_allow_upload_to_a_deleted_root(self):
        task_id = '11111111-1111-4111-8111-111111111111'
        attachment = {'id': '22222222-2222-4222-8222-222222222222',
                      'filename': 'report.xlsx', 'size_bytes': 5}
        envelope = {'eventPayload': EVENT}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            slack_cli = root / 'slack.py'; slack_cli.write_text('# fake')
            config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1',
                      'serverUrl': 'https://multica.test', 'slackCliPath': str(slack_cli)}
            config_path = root / 'config.json'; config_path.write_text(json.dumps(config))
            body = root / 'body.txt'; body.write_text('answer')
            identity = reply.delivery_identity(config, 'I1', None)
            state_path, _ = reply.delivery_paths(config_path, identity)
            reply.write_delivery_state(state_path, {'version': 1, 'phase': 'sent', 'messageTs': '102.000001'})
            def runner(command, **_kwargs):
                self.assertEqual(command[5:7], ['attachment', 'download'])
                output_dir = Path(command[command.index('--output-dir') + 1])
                (output_dir / 'report.xlsx').write_bytes(b'abcde')
                return subprocess.CompletedProcess(command, 0, '', '')
            def opener(request, **_kwargs):
                self.assertIsNone(request.data)
                return io.BytesIO(b'{"ok":true,"messages":[]}')
            with patch.object(reply, 'read_source', return_value=envelope), \
                    patch.object(reply, 'task_attachments', return_value=[attachment]), \
                    patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test', 'MULTICA_TASK_ID': task_id}), \
                    self.assertRaisesRegex(ValueError, 'slack_thread_not_found'):
                reply.main(['--config', str(config_path), '--issue-id', 'I1', '--text-file', str(body),
                            '--deliver-task-attachments'], runner=runner, opener=opener)
            attachment_state, _ = reply.attachment_delivery_paths(config_path, identity, attachment)
            self.assertFalse(attachment_state.exists())
            self.assertEqual(reply.read_delivery_state(state_path)['phase'], 'sent')

    def test_attachment_receipts_survive_reordering_and_added_files(self):
        attachments = [{'id': f'{index}' * 8 + '-2222-4222-8222-222222222222',
                        'filename': f'{index}.txt', 'size_bytes': 5} for index in (1, 2, 3)]
        envelope = {'eventPayload': EVENT}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            slack_cli = root / 'slack.py'; slack_cli.write_text('# fake')
            config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1',
                      'serverUrl': 'https://multica.test', 'slackCliPath': str(slack_cli)}
            config_path = root / 'config.json'; config_path.write_text(json.dumps(config))
            identity = reply.delivery_identity(config, 'I1', None)
            uploads = []
            def runner(command, **_kwargs):
                if command[0] == 'multica':
                    item = next(item for item in attachments if item['id'] in command)
                    output_dir = Path(command[command.index('--output-dir') + 1])
                    (output_dir / item['filename']).write_bytes(b'abcde')
                    return subprocess.CompletedProcess(command, 0, '', '')
                name = Path(command[command.index('--file') + 1]).name
                uploads.append(name)
                report = {'operation_status': 'succeeded', 'uploaded': [{'id': 'F' + name[0]}],
                          'actor': {'selected': 'user', 'team_id': 'T1'},
                          'channel': {'id': 'C1'}, 'thread_ts': '100.000001'}
                return subprocess.CompletedProcess(command, 0, json.dumps(report), '')
            with patch.object(reply, 'verify_reply_root'):
                reply.upload_task_attachments(config_path, config, envelope, identity, attachments[:2],
                                              runner=runner, token='xoxp-test')
                result = reply.upload_task_attachments(config_path, config, envelope, identity, attachments[::-1],
                                                      runner=runner, token='xoxp-test')
            self.assertEqual(uploads, ['1.txt', '2.txt', '3.txt'])
            self.assertEqual(result['count'], 3)

    def test_unknown_attachment_result_is_not_repeated_after_collection_changes(self):
        attachment = {'id': '22222222-2222-4222-8222-222222222222',
                      'filename': 'report.xlsx', 'size_bytes': 5}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            slack_cli = root / 'slack.py'; slack_cli.write_text('# fake')
            config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1',
                      'serverUrl': 'https://multica.test', 'slackCliPath': str(slack_cli)}
            config_path = root / 'config.json'; config_path.write_text(json.dumps(config))
            identity = reply.delivery_identity(config, 'I1', None)
            uploads = []
            def runner(command, **_kwargs):
                if command[0] == 'multica':
                    output_dir = Path(command[command.index('--output-dir') + 1])
                    (output_dir / 'report.xlsx').write_bytes(b'abcde')
                    return subprocess.CompletedProcess(command, 0, '', '')
                uploads.append(command)
                raise subprocess.TimeoutExpired(command, 180)
            with patch.object(reply, 'verify_reply_root'):
                for items in ([attachment], [attachment, {**attachment, 'id': '33333333-3333-4333-8333-333333333333'}]):
                    with self.assertRaisesRegex(ValueError, 'slack_attachment_delivery_unknown'):
                        reply.upload_task_attachments(config_path, config, {'eventPayload': EVENT}, identity, items,
                                                      runner=runner, token='xoxp-test')
            self.assertEqual(len(uploads), 1)

    def test_upload_unknown_keeps_file_id_and_rejects_mismatched_success(self):
        attachment = {'id': '22222222-2222-4222-8222-222222222222',
                      'filename': 'report.xlsx', 'size_bytes': 5}
        cases = [
            (5, {'status': 'unknown', 'retry_safe': False, 'delivery_phase': 'complete_upload',
                 'completed_files': [{'id': 'F123', 'title': 'private filename'}]}),
            (0, {'operation_status': 'succeeded', 'uploaded': [{'id': 'F123'}],
                 'actor': {'selected': 'user', 'team_id': 'T1'},
                 'channel': {'id': 'C1'}, 'thread_ts': '999.000001'}),
            (0, []),
        ]
        for returncode, report in cases:
            with self.subTest(report=report), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                slack_cli = root / 'slack.py'; slack_cli.write_text('# fake')
                config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1',
                          'serverUrl': 'https://multica.test', 'slackCliPath': str(slack_cli)}
                config_path = root / 'config.json'; config_path.write_text(json.dumps(config))
                identity = reply.delivery_identity(config, 'I1', None)
                def runner(command, **_kwargs):
                    if command[0] == 'multica':
                        output_dir = Path(command[command.index('--output-dir') + 1])
                        (output_dir / 'report.xlsx').write_bytes(b'abcde')
                        return subprocess.CompletedProcess(command, 0, '', '')
                    return subprocess.CompletedProcess(command, returncode, json.dumps(report), '')
                with patch.object(reply, 'verify_reply_root'), \
                        self.assertRaisesRegex(ValueError, 'slack_attachment_delivery_unknown'):
                    reply.upload_task_attachments(config_path, config, {'eventPayload': EVENT}, identity,
                                                  [attachment], runner=runner, token='xoxp-test')
                state_path, _ = reply.attachment_delivery_paths(config_path, identity, attachment)
                receipt = reply.read_attachment_state(state_path)
                self.assertEqual(receipt['phase'], 'attempting')
                if returncode:
                    self.assertEqual(receipt['fileIds'], ['F123'])
                    self.assertEqual(receipt['deliveryPhase'], 'complete_upload')
                    self.assertNotIn('private filename', state_path.read_text())

    def test_persisted_sent_delivery_skips_history_and_post_even_for_a_long_thread(self):
        envelope = {'eventPayload': {**EVENT, 'messageTs': '101.000001'}}
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        marker_text = '<!-- relay-thread:x -->\n' + json.dumps(envelope)
        def runner(command, **_kwargs):
            body = {'workspace_id': 'W1', 'project_id': 'P1', 'assignee_id': 'A1', 'assignee_type': 'agent',
                    'description': marker_text}
            return subprocess.CompletedProcess(command, 0, json.dumps(body), '')
        def opener(request, timeout=0):
            self.fail('persisted sent delivery must not call Slack again')
        with tempfile.TemporaryDirectory() as directory:
            config_path, text_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
            config_path.write_text(json.dumps(config)); text_path.write_text('answer')
            identity = reply.delivery_identity(config, 'I1', None)
            state_path, _ = reply.delivery_paths(config_path, identity)
            reply.write_delivery_state(state_path, {'version': 1, 'phase': 'sent', 'messageTs': '102.000001'})
            output = io.StringIO()
            with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test'}), redirect_stdout(output):
                reply.main(['--config', str(config_path), '--issue-id', 'I1', '--text-file', str(text_path)],
                           opener=opener, runner=runner)
        self.assertEqual(json.loads(output.getvalue())['duplicate'], True)

    def test_unknown_attempt_recovers_marker_from_attempt_time_without_posting(self):
        envelope = {'eventPayload': {**EVENT, 'messageTs': '1.000001'}}
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        marker_text = '<!-- relay-thread:x -->\n' + json.dumps(envelope)
        def runner(command, **_kwargs):
            body = {'workspace_id': 'W1', 'project_id': 'P1', 'assignee_id': 'A1', 'assignee_type': 'agent',
                    'description': marker_text}
            return subprocess.CompletedProcess(command, 0, json.dumps(body), '')
        calls = []
        def opener(request, timeout=0):
            calls.append(request.full_url)
            self.assertIsNone(request.data)
            block_id = 'relay-delivery-' + reply.delivery_identity(config, 'I1', None)
            body = {'ok': True, 'messages': [{'ts': '102.000001', 'blocks': [
                {'type': 'context', 'block_id': block_id, 'elements': []}]}]}
            return io.BytesIO(json.dumps(body).encode())
        with tempfile.TemporaryDirectory() as directory:
            config_path, text_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
            config_path.write_text(json.dumps(config)); text_path.write_text('answer')
            identity = reply.delivery_identity(config, 'I1', None)
            state_path, _ = reply.delivery_paths(config_path, identity)
            reply.write_delivery_state(state_path, {'version': 1, 'phase': 'attempting', 'attemptedAt': '100.000001',
                                                    'lookupFromTs': '1.000001'})
            output = io.StringIO()
            with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test'}), redirect_stdout(output):
                reply.main(['--config', str(config_path), '--issue-id', 'I1', '--text-file', str(text_path)],
                           opener=opener, runner=runner)
            self.assertEqual(reply.read_delivery_state(state_path)['phase'], 'sent')
        self.assertEqual(len(calls), 1)
        self.assertEqual(json.loads(output.getvalue())['duplicate'], True)

    def test_unknown_attempt_without_marker_never_reposts(self):
        envelope = {'eventPayload': {**EVENT, 'messageTs': '1.000001'}}
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        marker_text = '<!-- relay-thread:x -->\n' + json.dumps(envelope)
        def runner(command, **_kwargs):
            body = {'workspace_id': 'W1', 'project_id': 'P1', 'assignee_id': 'A1', 'assignee_type': 'agent',
                    'description': marker_text}
            return subprocess.CompletedProcess(command, 0, json.dumps(body), '')
        calls = []
        def opener(request, timeout=0):
            calls.append((request.full_url, request.data))
            return io.BytesIO(json.dumps({'ok': True, 'messages': []}).encode())
        with tempfile.TemporaryDirectory() as directory:
            config_path, text_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
            config_path.write_text(json.dumps(config)); text_path.write_text('answer')
            identity = reply.delivery_identity(config, 'I1', None)
            state_path, _ = reply.delivery_paths(config_path, identity)
            state = {'version': 1, 'phase': 'attempting', 'attemptedAt': '100.000001', 'lookupFromTs': '1.000001'}
            reply.write_delivery_state(state_path, state)
            with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test'}):
                with self.assertRaisesRegex(ValueError, 'slack_delivery_unknown'):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--text-file', str(text_path)],
                               opener=opener, runner=runner)
            self.assertEqual(reply.read_delivery_state(state_path), state)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0][1])

    def test_ambiguous_send_results_keep_intent_and_recover_without_another_post(self):
        cases = ['internal_error', 'fatal_error', 'service_unavailable', 'unrecognized_error', 'malformed', 'http_503']
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        envelope = {'eventPayload': {**EVENT, 'messageTs': '101.000001'}}
        for failure in cases:
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                config_path, body_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
                config_path.write_text(json.dumps(config)); body_path.write_text('answer')
                calls, posted = [], []
                def opener(request, timeout=0):
                    calls.append(request.get_method())
                    if request.data is not None:
                        posted.append(json.loads(request.data))
                        if failure == 'http_503':
                            raise HTTPError(request.full_url, 503, 'unavailable', {}, io.BytesIO(b'private response'))
                        if failure == 'malformed':
                            return io.BytesIO(b'not json')
                        return io.BytesIO(json.dumps({'ok': False, 'error': failure}).encode())
                    return io.BytesIO(json.dumps({'ok': True, 'messages': [
                        {'ts': '102.000001', 'blocks': posted[0]['blocks']}]}).encode())
                args = ['--config', str(config_path), '--issue-id', 'I1', '--text-file', str(body_path)]
                with patch.object(reply, 'read_source', return_value=envelope), \
                        patch.object(reply, 'verify_reply_root'), \
                        patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test'}), redirect_stdout(io.StringIO()):
                    with self.assertRaises((ValueError, OSError)):
                        reply.main(args, opener=opener)
                    state_path, _ = reply.delivery_paths(config_path, reply.delivery_identity(config, 'I1', None))
                    self.assertEqual(reply.read_delivery_state(state_path)['phase'], 'attempting')
                    reply.main(args, opener=opener)
                    self.assertEqual(reply.read_delivery_state(state_path)['phase'], 'sent')
                self.assertEqual(calls, ['POST', 'GET'])

    def test_rate_limits_persist_retry_after_then_allow_a_single_send(self):
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        envelope = {'eventPayload': {**EVENT, 'messageTs': '101.000001'}}
        for error_code in ('http_429', 'rate_limited', 'ratelimited'):
            with self.subTest(error_code=error_code), tempfile.TemporaryDirectory() as directory:
                config_path, body_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
                config_path.write_text(json.dumps(config)); body_path.write_text('answer')
                calls, posted = [], []
                def opener(request, timeout=0):
                    calls.append(request.get_method())
                    if len(calls) == 1:
                        headers = Message(); headers['Retry-After'] = '30'
                        if error_code == 'http_429':
                            raise HTTPError(request.full_url, 429, 'Too Many Requests', headers, io.BytesIO(b'ratelimited'))
                        response = io.BytesIO(json.dumps({'ok': False, 'error': error_code}).encode())
                        response.headers = headers
                        return response
                    if request.data is not None:
                        posted.append(json.loads(request.data))
                        return io.BytesIO(json.dumps({'ok': True, 'channel': 'C1', 'ts': '131.000001'}).encode())
                    return io.BytesIO(json.dumps({'ok': True, 'messages': [
                        {'ts': '131.000001', 'blocks': posted[0]['blocks']}]}).encode())
                args = ['--config', str(config_path), '--issue-id', 'I1', '--text-file', str(body_path)]
                with patch.object(reply, 'read_source', return_value=envelope), \
                        patch.object(reply, 'verify_reply_root'), \
                        patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test'}), \
                        patch.object(reply.time, 'time', return_value=1000.0) as now, redirect_stdout(io.StringIO()):
                    with self.assertRaises((ValueError, OSError)):
                        reply.main(args, opener=opener)
                    state_path, _ = reply.delivery_paths(config_path, reply.delivery_identity(config, 'I1', None))
                    self.assertEqual(reply.read_delivery_state(state_path)['phase'], 'rate_limited')
                    now.return_value = 1010.0
                    with self.assertRaisesRegex(ValueError, 'slack_rate_limited'):
                        reply.main(args, opener=opener)
                    self.assertEqual(calls, ['POST'])
                    now.return_value = 1030.0
                    reply.main(args, opener=opener)
                    self.assertEqual(reply.read_delivery_state(state_path)['phase'], 'sent')
                self.assertEqual(calls, ['POST', 'POST', 'GET'])
                self.assertEqual(len(posted), 1)


    def test_definite_json_rejection_allows_a_later_corrected_send(self):
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        envelope = {'eventPayload': {**EVENT, 'messageTs': '101.000001'}}
        with tempfile.TemporaryDirectory() as directory:
            config_path, body_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
            config_path.write_text(json.dumps(config)); body_path.write_text('answer')
            calls, posted = [], []
            def opener(request, timeout=0):
                calls.append(request.get_method())
                if len(calls) == 1:
                    return io.BytesIO(b'{"ok":false,"error":"invalid_blocks"}')
                if request.data is not None:
                    posted.append(json.loads(request.data))
                    return io.BytesIO(b'{"ok":true,"channel":"C1","ts":"102.000001"}')
                return io.BytesIO(json.dumps({'ok': True, 'messages': [
                    {'ts': '102.000001', 'blocks': posted[0]['blocks']}]}).encode())
            args = ['--config', str(config_path), '--issue-id', 'I1', '--text-file', str(body_path)]
            with patch.object(reply, 'read_source', return_value=envelope), \
                    patch.object(reply, 'verify_reply_root'), \
                    patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test'}), redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(ValueError, 'slack_send_rejected'):
                    reply.main(args, opener=opener)
                body_path.write_text('corrected body')
                reply.main(args, opener=opener)
            self.assertEqual(calls, ['POST', 'POST', 'GET'])
            self.assertEqual(len(posted), 1)

    def test_rate_limited_readback_keeps_the_accepted_send(self):
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        envelope = {'eventPayload': {**EVENT, 'messageTs': '101.000001'}}
        with tempfile.TemporaryDirectory() as directory:
            config_path, body_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
            config_path.write_text(json.dumps(config)); body_path.write_text('answer')
            identity = reply.delivery_identity(config, 'I1', None)
            state_path, _ = reply.delivery_paths(config_path, identity)
            state = {'version': 1, 'phase': 'accepted', 'messageTs': '102.000001'}
            reply.write_delivery_state(state_path, state)
            def opener(request, timeout=0):
                self.assertIsNone(request.data)
                headers = Message(); headers['Retry-After'] = '30'
                raise HTTPError(request.full_url, 429, 'Too Many Requests', headers, io.BytesIO())
            args = ['--config', str(config_path), '--issue-id', 'I1', '--text-file', str(body_path)]
            with patch.object(reply, 'read_source', return_value=envelope), patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test'}):
                with self.assertRaisesRegex(ValueError, 'slack_rate_limited'):
                    reply.main(args, opener=opener)
            self.assertEqual(reply.read_delivery_state(state_path), state)

    def test_delivery_state_syncs_file_and_parent_directory(self):
        real_fsync = os.fsync
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'; config_path.write_text('{}')
            state_path, _ = reply.delivery_paths(config_path, 'a' * 64)
            with patch.object(reply.os, 'fsync', side_effect=real_fsync) as synced:
                reply.write_delivery_state(state_path, {'version': 1, 'phase': 'sent', 'messageTs': '1.000001'})
            self.assertEqual(synced.call_count, 2)
            self.assertEqual(state_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(state_path.parent.stat().st_mode & 0o777, 0o700)

    def test_delivery_lock_fails_fast_for_same_source(self):
        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory) / 'delivery.lock'
            with reply.delivery_lock(lock_path):
                with self.assertRaisesRegex(ValueError, 'reply_delivery_busy'):
                    reply.delivery_lock(lock_path)

    def test_source_read_rejects_wrong_issue_scope(self):
        config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        def runner(command, **_kwargs):
            body = {'workspace_id': 'OTHER', 'project_id': 'P1', 'assignee_id': 'A1', 'assignee_type': 'agent',
                    'description': '<!-- relay-thread:x -->\n{}'}
            return subprocess.CompletedProcess(command, 0, json.dumps(body), '')
        with self.assertRaisesRegex(ValueError, 'invalid_issue_scope'):
            reply.read_source(config, 'I1', None, runner)


OWNER = '9c0ffee0-0000-4000-8000-000000000001'


class OwnerCommentSourceTests(unittest.TestCase):
    config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test',
              'ownerMulticaUserId': OWNER}
    thread = {'eventPayload': {**EVENT, 'messageTs': '100.000001'}}

    def runner(self, comment, nested=False, description=None):
        commands = []
        def run(command, **_kwargs):
            commands.append(command)
            if command[5:8] == ['issue', 'get', 'I1']:
                body = {'workspace_id': 'W1', 'project_id': 'P1', 'assignee_id': 'A1', 'assignee_type': 'agent',
                        'description': description if description is not None
                        else '<!-- relay-thread:x -->\n' + json.dumps(self.thread)}
            elif '--tail' in command:
                body = [{'id': 'ROOT', 'author_type': 'agent', 'content': 'agent result'}] if nested else [comment]
            else:
                body = [{'id': 'ROOT', 'author_type': 'agent', 'content': 'agent result'}, comment]
            return subprocess.CompletedProcess(command, 0, json.dumps(body), '')
        return run, commands

    def comment(self, **fields):
        return {'id': 'C9', 'issue_id': 'I1', 'author_type': 'member', 'author_id': OWNER,
                'content': '回 Slack 说已经处理好了', **fields}

    def test_owner_comment_replies_to_issue_thread_with_its_own_delivery_identity(self):
        run, _ = self.runner(self.comment())
        envelope, kind = reply.read_reply_source(self.config, 'I1', 'C9', run)
        self.assertEqual((envelope['eventPayload'], kind), (self.thread['eventPayload'], 'owner_comment'))
        self.assertNotEqual(reply.delivery_identity(self.config, 'I1', 'C9'),
                            reply.delivery_identity(self.config, 'I1', None))

    def test_nested_owner_reply_is_found_in_the_full_thread(self):
        run, commands = self.runner(self.comment(), nested=True)
        self.assertEqual(reply.read_reply_source(self.config, 'I1', 'C9', run)[1], 'owner_comment')
        self.assertIn('--full', commands[-1])

    def test_other_authors_agents_and_unconfigured_owner_are_rejected(self):
        cases = [(self.config, self.comment(author_id='11111111-1111-1111-1111-111111111111')),
                 (self.config, self.comment(author_type='agent', author_id=self.config['agentId'])),
                 (self.config, self.comment(issue_id='I2')),
                 ({**self.config, 'ownerMulticaUserId': None}, self.comment()),
                 ({**self.config, 'ownerMulticaUserId': 'Perfecto'}, self.comment())]
        for config, comment in cases:
            run, _ = self.runner(comment)
            with self.subTest(config=config.get('ownerMulticaUserId'), comment=comment), \
                    self.assertRaisesRegex(ValueError, 'invalid_relay_source'):
                reply.read_reply_source(config, 'I1', 'C9', run)

    def test_owner_comment_requires_a_relay_issue(self):
        run, _ = self.runner(self.comment(), description='manual issue')
        with self.assertRaisesRegex(ValueError, 'invalid_relay_source'):
            reply.read_reply_source(self.config, 'I1', 'C9', run)

    def test_relay_marker_wins_even_when_posted_as_owner(self):
        marked = self.comment(content='<!-- relay-message:x -->\n' + json.dumps(
            {'eventPayload': {**EVENT, 'messageTs': '105.000001'}}))
        run, _ = self.runner(marked)
        envelope, kind = reply.read_reply_source(self.config, 'I1', 'C9', run)
        self.assertEqual((envelope['eventPayload']['messageTs'], kind), ('105.000001', 'relay'))

    def test_start_reaction_cleanup_is_not_applicable_and_touches_no_slack(self):
        run, _ = self.runner(self.comment())
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'
            config_path.write_text(json.dumps(self.config))
            output = io.StringIO()
            with patch.object(reply, 'slack_call') as call, redirect_stdout(output):
                reply.main(['--config', str(config_path), '--issue-id', 'I1', '--comment-id', 'C9',
                            '--clear-start-reaction'], runner=run)
        call.assert_not_called()
        self.assertEqual(json.loads(output.getvalue()),
                         {'ok': True, 'action': 'not_applicable', 'session_status': 'disabled'})

    def test_cleanup_still_resets_session_and_rejects_extra_arguments(self):
        run, _ = self.runner(self.comment())
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'
            config_path.write_text(json.dumps(self.config))
            base = ['--config', str(config_path), '--issue-id', 'I1', '--comment-id', 'C9', '--clear-start-reaction']
            with self.assertRaisesRegex(ValueError, 'invalid_cleanup_arguments'):
                reply.main(base + ['--run-context-file', 'x'], runner=run)
            with patch.object(reply, 'update_session_status', return_value='active') as status, \
                    redirect_stdout(io.StringIO()):
                reply.main(base, runner=run)
        status.assert_called_once()
        self.assertEqual(status.call_args.args[3], 'active')

    def test_both_lookups_missing_is_source_comment_missing(self):
        run, _ = self.runner(self.comment(id='OTHER'), nested=True)
        with self.assertRaisesRegex(ValueError, 'source_comment_missing'):
            reply.read_reply_source(self.config, 'I1', 'C9', run)

    def test_found_root_does_not_read_the_full_thread(self):
        run, commands = self.runner(self.comment())
        reply.read_reply_source(self.config, 'I1', 'C9', run)
        self.assertFalse(any('--full' in command for command in commands))

    def test_missing_comment_issue_id_is_rejected(self):
        comment = self.comment()
        del comment['issue_id']
        run, _ = self.runner(comment)
        with self.assertRaisesRegex(ValueError, 'invalid_relay_source'):
            reply.read_reply_source(self.config, 'I1', 'C9', run)

    def test_scheduled_wakeup_cannot_descend_from_an_owner_comment(self):
        with patch.object(reply, 'multica_json', side_effect=[
                [{'id': '11111111-1111-4111-8111-111111111111', 'issue_id': 'I1', 'workspace_id': 'W1', 'status': 'running',
                  'wakeup_id': 'WK', 'agent_id': 'A1', 'trigger_comment_id': 'C9'}],
                {'id': 'WK', 'workspace_id': 'W1', 'issue_id': 'I1', 'agent_id': 'A1',
                 'parent_comment_id': 'C9', 'kind': 'at'}]), \
                patch.object(reply, 'read_reply_source', return_value=(self.thread, 'owner_comment')):
            with self.assertRaisesRegex(ValueError, 'invalid_wakeup_source'):
                reply.read_wakeup_source(self.config, 'I1', None, '11111111-1111-4111-8111-111111111111')

    def test_owner_comment_retry_returns_the_persisted_send(self):
        run, _ = self.runner(self.comment())
        posted = []
        def opener(request, timeout=0):
            if request.full_url.endswith('/chat.postMessage'):
                posted.append(json.loads(request.data))
                body = {'ok': True, 'channel': 'C1', 'ts': '102.000001'}
            else:
                messages = ([{'ts': '102.000001', 'blocks': posted[0]['blocks']}] if posted
                            else [{'ts': '100.000001', 'blocks': []}])
                body = {'ok': True, 'messages': messages, 'response_metadata': {'next_cursor': ''}}
            return io.BytesIO(json.dumps(body).encode())
        with tempfile.TemporaryDirectory() as directory:
            config_path, text_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
            config_path.write_text(json.dumps(self.config)); text_path.write_text('answer')
            args = ['--config', str(config_path), '--issue-id', 'I1', '--comment-id', 'C9', '--text-file', str(text_path)]
            results = []
            for _ in range(2):
                output = io.StringIO()
                with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'xoxp-test'}), redirect_stdout(output):
                    reply.main(args, opener=opener, runner=run)
                results.append(json.loads(output.getvalue()))
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0]['thread_ts'], EVENT['threadTs'])
        self.assertEqual([r['duplicate'] for r in results], [False, True])



class SquadHandoffTests(unittest.TestCase):
    config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test',
              'assigneeType': 'squad', 'assigneeId': 'S1'}
    first = {'eventPayload': {**EVENT, 'messageTs': '100.000001'}}
    follow = {'eventPayload': {**EVENT, 'messageTs': '150.000001'}}

    def runner(self, rows, assignee=('squad', 'S1')):
        def run(command, **_kwargs):
            if command[5:8] == ['issue', 'get', 'I1']:
                body = {'workspace_id': 'W1', 'project_id': 'P1', 'assignee_type': assignee[0], 'assignee_id': assignee[1],
                        'description': '<!-- relay-thread:x -->\n' + json.dumps(self.first)}
            elif '--tail' in command:
                body = [r for r in rows if not r.get('parent_id')]
            else:
                body = rows
            return subprocess.CompletedProcess(command, 0, json.dumps(body), '')
        return run

    def handoff(self, **fields):
        return {'id': 'H1', 'issue_id': 'I1', 'author_type': 'agent', 'author_id': 'A2', 'parent_id': 'R1', 'content': 'review done', **fields}

    def test_member_handoff_under_a_slack_follow_up_answers_that_follow_up(self):
        root = {'id': 'R1', 'issue_id': 'I1', 'author_type': 'member', 'content': '<!-- relay-message:x -->\n' + json.dumps(self.follow)}
        envelope, kind = reply.read_reply_source(self.config, 'I1', 'H1', self.runner([root, self.handoff()]))
        self.assertEqual((envelope['eventPayload']['messageTs'], kind), ('150.000001', 'handoff'))

    def test_member_handoff_in_an_agent_thread_answers_the_first_request(self):
        root = {'id': 'R1', 'issue_id': 'I1', 'author_type': 'agent', 'content': 'dispatching'}
        envelope, kind = reply.read_reply_source(self.config, 'I1', 'H1', self.runner([root, self.handoff()]))
        self.assertEqual((envelope['eventPayload']['messageTs'], kind), ('100.000001', 'handoff'))
        self.assertNotEqual(reply.delivery_identity(self.config, 'I1', 'H1'), reply.delivery_identity(self.config, 'I1', None))

    def test_delegated_agent_handoff_counts_in_agent_mode_but_own_comments_do_not(self):
        root = {'id': 'R1', 'issue_id': 'I1', 'author_type': 'agent', 'content': 'dispatching'}
        agent_config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test',
                        'agentId': 'A1'}
        rows = [root, self.handoff()]
        envelope, kind = reply.read_reply_source(agent_config, 'I1', 'H1', self.runner(rows, ('agent', 'A1')))
        self.assertEqual((envelope['eventPayload']['messageTs'], kind), ('100.000001', 'handoff'))
        with self.assertRaisesRegex(ValueError, 'invalid_relay_source'):
            reply.read_reply_source(agent_config, 'I1', 'H1', self.runner([root, self.handoff(author_id='A1')], ('agent', 'A1')))
        with self.assertRaisesRegex(ValueError, 'invalid_relay_source'):
            reply.read_reply_source(self.config, 'I1', 'H1', self.runner([root, self.handoff(author_type='member', author_id='someone')]))

class MulticaReadRetryTests(unittest.TestCase):
    config = {'serverUrl': 'https://multica.test', 'workspaceId': 'W1'}

    def read(self, outcomes):
        calls, sleeps = [], []

        def runner(command, **kwargs):
            calls.append(command)
            outcome = outcomes[len(calls) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            return subprocess.CompletedProcess(command, outcome[0], outcome[1], '')
        try:
            return reply.multica_json(self.config, ['issue', 'get', 'I1'], runner, sleep=sleeps.append), calls, sleeps
        except ValueError as error:
            return error, calls, sleeps

    def test_transient_failures_are_retried_until_a_read_succeeds(self):
        result, calls, sleeps = self.read([(1, ''), subprocess.TimeoutExpired('multica', 15), (0, '{"id": "I1"}')])
        self.assertEqual(result, {'id': 'I1'})
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [2, 5])

    def test_persistent_failure_reports_multica_read_failed(self):
        result, calls, sleeps = self.read([(1, ''), (0, 'not json'), (1, '')])
        self.assertEqual(str(result), 'multica_read_failed')
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [2, 5])

    def test_a_successful_read_runs_once(self):
        result, calls, sleeps = self.read([(0, '[]')])
        self.assertEqual((result, len(calls), sleeps), ([], 1, []))


class CurrentRunTests(unittest.TestCase):
    config = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
    task = '22222222-2222-4222-8222-222222222222'

    def resolve(self, run=None, wakeup=None, comment_id=None, task=None):
        run = {'id': self.task, 'issue_id': 'I1', 'workspace_id': 'W1', 'status': 'running',
               'trigger_comment_id': 'C7', **(run or {})}
        replies = [[run]] + ([wakeup] if wakeup is not None else [])
        with patch.object(reply, 'multica_json', side_effect=replies):
            return reply.resolve_current_run(self.config, 'I1', comment_id, task or self.task)

    def test_follow_up_uses_the_runs_own_trigger_comment(self):
        self.assertEqual(self.resolve(), ('C7', False))
        self.assertEqual(self.resolve(run={'trigger_comment_id': None}), (None, False))

    def test_only_time_wakeups_become_scheduled_occurrences(self):
        self.assertEqual(self.resolve(run={'wakeup_id': 'WK'}, wakeup={'kind': 'cron'}), ('C7', True))
        self.assertEqual(self.resolve(run={'wakeup_id': 'WK'}, wakeup={'kind': 'event'}), ('C7', False))

    def test_wrong_or_finished_run_and_mismatched_comment_are_rejected(self):
        for changes in [{'status': 'completed'}, {'issue_id': 'I2'}, {'workspace_id': 'W2'}]:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'invalid_current_run'):
                self.resolve(run=changes)
        with self.assertRaisesRegex(ValueError, 'invalid_current_run'):
            self.resolve(task='not-a-uuid')
        with self.assertRaisesRegex(ValueError, 'current_run_comment_mismatch'):
            self.resolve(comment_id='OTHER')

    def test_main_collects_statistics_and_routes_the_trigger_comment(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path, text_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
            config_path.write_text(json.dumps(self.config)); text_path.write_text('answer')
            with patch.object(reply, 'resolve_current_run', return_value=('C7', False)) as resolve, \
                    patch.object(reply, 'collect_run_context', return_value=None) as collect, \
                    patch.object(reply, 'read_source', return_value={'eventPayload': {**EVENT, 'messageTs': '101.000001'}}) as read, \
                    redirect_stdout(io.StringIO()):
                reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run',
                            '--text-file', str(text_path), '--dry-run'])
        resolve.assert_called_once()
        collect.assert_called_once()
        self.assertEqual(read.call_args.args[2], 'C7')

    def test_scheduled_cleanup_is_not_applicable_and_wakeup_flag_conflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'
            config_path.write_text(json.dumps(self.config))
            base = ['--config', str(config_path), '--issue-id', 'I1', '--current-run']
            output = io.StringIO()
            with patch.object(reply, 'resolve_current_run', return_value=('C7', True)), \
                    patch.object(reply, 'read_wakeup_source', return_value=({'eventPayload': EVENT}, 'C7', 'occ')), \
                    patch.object(reply, 'update_session_status', return_value='active') as status, \
                    redirect_stdout(output):
                reply.main(base + ['--clear-start-reaction'])
            self.assertEqual(json.loads(output.getvalue()), {'ok': True, 'action': 'not_applicable', 'session_status': 'active'})
            self.assertEqual(status.call_args.args[3], 'active')
            with self.assertRaisesRegex(ValueError, 'invalid_current_run_arguments'):
                reply.main(base + ['--wakeup-run', '--text-file', 'x'])

    def test_failed_statistics_collection_returns_none(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'run_context.py'
            script.write_text('raise SystemExit(1)')
            failing = lambda command, **kwargs: subprocess.CompletedProcess(command, 1, '', '')
            self.assertIsNone(reply.collect_run_context('I1', failing, script))
            self.assertIsNone(reply.collect_run_context('I1', failing, Path(directory) / 'missing.py'))

    def test_collected_statistics_are_removed_and_a_bad_file_never_blocks_the_reply(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path, text_path = Path(directory) / 'config.json', Path(directory) / 'body.txt'
            config_path.write_text(json.dumps(self.config)); text_path.write_text('answer')
            stats_dir = Path(tempfile.mkdtemp()); stats = stats_dir / 'run-context.json'
            stats.write_text(json.dumps({'version': 1, 'issue_id': 'OTHER'}))
            output = io.StringIO()
            with patch.object(reply, 'resolve_current_run', return_value=(None, False)), \
                    patch.object(reply, 'collect_run_context', return_value=str(stats)), \
                    patch.object(reply, 'read_source', return_value={'eventPayload': {**EVENT, 'messageTs': '101.000001'}}), \
                    redirect_stdout(output):
                reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run',
                            '--text-file', str(text_path), '--dry-run'])
            self.assertFalse(stats_dir.exists())
            self.assertEqual(json.loads(output.getvalue())['thread_ts'], EVENT['threadTs'])

    def test_successful_collection_returns_the_written_file(self):
        def runner(command, **kwargs):
            Path(command[command.index('--output') + 1]).write_text('{}')
            return subprocess.CompletedProcess(command, 0, '', '')
        path = reply.collect_run_context('I1', runner)
        try:
            self.assertTrue(Path(path).is_file())
        finally:
            shutil.rmtree(Path(path).parent)


class TeamReplyTests(unittest.TestCase):
    def config(self, **fields):
        return {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.example',
                'assigneeType': 'squad', 'assigneeId': 'S1', **fields}

    def source(self, config, kind, target):
        issue = {'workspace_id': 'W1', 'project_id': 'P1', 'assignee_type': kind, 'assignee_id': target,
                 'description': '<!-- relay-thread:test -->\n' + json.dumps({'eventPayload': EVENT})}
        runner = lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 0, json.dumps(issue))
        return reply.read_source(config, 'I1', None, runner)

    def test_team_accepts_its_source_and_rejects_other_assignment(self):
        config = self.config()
        self.assertEqual(self.source(config, 'squad', 'S1')['eventPayload'], EVENT)
        for kind, target in [('agent', 'S1'), ('squad', 'other'), ('agent', 'A1')]:
            with self.assertRaisesRegex(ValueError, 'invalid_issue_scope'):
                self.source(config, kind, target)

    def test_migration_preserves_existing_delivery_identity_and_requires_legacy_scope(self):
        old = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1'}
        migrated = self.config(threadScopeId='A1', legacyAgentId='A1')
        self.assertEqual(reply.delivery_identity(old, 'I1', 'C1'), reply.delivery_identity(migrated, 'I1', 'C1'))
        self.assertEqual(self.source(migrated, 'agent', 'A1')['eventPayload'], EVENT)
        with self.assertRaisesRegex(ValueError, 'invalid_migration_scope'):
            self.source(self.config(legacyAgentId='A1'), 'agent', 'A1')

    def test_agent_mode_keeps_threads_from_the_former_squad(self):
        agent = {**CONFIG, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.example',
                 'agentId': 'A1', 'threadScopeId': 'A1'}
        squad_era = self.config(threadScopeId='A1', legacyAgentId='A1')
        migrated = {**agent, 'legacySquadId': 'S1'}
        self.assertEqual(reply.delivery_identity(squad_era, 'I1', 'C1'), reply.delivery_identity(migrated, 'I1', 'C1'))
        self.assertEqual(self.source(migrated, 'squad', 'S1')['eventPayload'], EVENT)
        self.assertEqual(self.source(migrated, 'agent', 'A1')['eventPayload'], EVENT)
        with self.assertRaisesRegex(ValueError, 'invalid_issue_scope'):
            self.source(agent, 'squad', 'S1')
        with self.assertRaisesRegex(ValueError, 'invalid_migration_scope'):
            self.source({**migrated, 'threadScopeId': 'other'}, 'agent', 'A1')

    def test_members_share_a_ledger_scope_and_team_hides_old_agent_snapshot(self):
        config = {**self.config(), 'footerStats': ['time', 'model']}
        self.assertEqual(reply.delivery_identity(config, 'I1', None),
                         reply.delivery_identity({**config, 'agentId': 'another-member'}, 'I1', None))
        envelope = {'replyContext': {'type': 'slack_reply_context', 'source': 'agent_config',
                    'status': 'available', 'agentId': 'A1', 'model': 'old-model'}}
        self.assertEqual(reply.render_footer(config, envelope), CONFIG['displayName'])

    def test_fast_marker_uses_verified_tier_with_current_model(self):
        cfg = {**CONFIG, 'footerStats': ['time', 'model']}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'stats.json'
            for tier, source, fast in [('priority', 'agent_config', True), ('default', 'agent_config', False),
                                       ('priority', None, False), ('unknown', 'agent_config', False)]:
                path.write_text(json.dumps({'version': 1, 'issue_id': 'I1', 'run_id': 'R1', 'statistics': {
                    'model': 'model', 'model_source': 'agent_config', 'service_tier': tier, 'service_tier_source': source}}))
                ctx = reply.parse_run_context(path, 'I1', 'R1')
                self.assertEqual('⚡ Fast' in reply.render_footer(cfg, {'eventPayload': EVENT}, ctx), fast)


class InterimAndSteerSupplementTests(unittest.TestCase):
    run_id = '11111111-1111-4111-8111-111111111111'
    sup_id = '22222222-2222-4222-8222-222222222222'

    def test_interim_reply_is_retry_safe_and_does_not_lock_out_final_reply(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'
            config = {
                **CONFIG,
                'workspaceId': 'W1',
                'projectId': 'P1',
                'serverUrl': 'https://multica.example',
                'queuedReaction': {'name': 'hourglass_flowing_sand', 'userId': 'U1', 'tokenEnv': 'SLACK_USER_TOKEN'},
                'sessionStatus': {'userId': 'UBOT', 'tokenEnv': 'SLACK_BOT_TOKEN'},
            }
            config_path.write_text(json.dumps(config))
            interim_file = Path(directory) / 'interim.md'
            final_file = Path(directory) / 'final.md'
            interim_file.write_text('正在排查，先回一句进度～')
            final_file.write_text('全部搞定了！')

            sent_blocks = []

            def fake_slack_call(token, method, payload=None, query=None, opener=None, timeout=20):
                if method == 'conversations.replies' and query and query.get('limit') == '1':
                    return {'ok': True, 'messages': [{'ts': EVENT['threadTs']}]}
                if method == 'chat.postMessage':
                    sent_blocks.append(payload['blocks'][-1]['block_id'])
                    return {'ok': True, 'channel': 'C1', 'ts': f'200.00000{len(sent_blocks)}'}
                if method == 'conversations.replies':
                    return {
                        'ok': True,
                        'messages': [
                            {'ts': f'200.00000{i + 1}', 'blocks': [{'type': 'context', 'block_id': bid}]}
                            for i, bid in enumerate(sent_blocks)
                        ],
                    }
                if method == 'auth.test':
                    return {'ok': True, 'team_id': 'T1', 'user_id': 'UBOT' if token == 'bot' else 'U1'}
                if method == 'agents.sessions.setStatus':
                    return {'ok': True}
                if method == 'reactions.get':
                    return {'ok': True, 'channel': 'C1', 'message': {'ts': query['timestamp'], 'reactions': []}}
                raise AssertionError(f'unexpected slack method: {method}')

            run_row = {
                'id': self.run_id,
                'issue_id': 'I1',
                'workspace_id': 'W1',
                'status': 'running',
                'trigger_comment_id': None,
                'supplement_comment_ids': [self.sup_id],
            }
            steered_env = {'eventPayload': {**EVENT, 'messageTs': '150.000001'}}

            with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'user', 'SLACK_BOT_TOKEN': 'bot', 'MULTICA_TASK_ID': self.run_id}), \
                    patch.object(reply, 'multica_json', return_value=[run_row]), \
                    patch.object(reply, 'collect_run_context', return_value=None), \
                    patch.object(reply, 'read_source', return_value={'eventPayload': {**EVENT, 'messageTs': '100.000001'}}), \
                    patch.object(reply, 'read_reply_source', return_value=(steered_env, 'relay')), \
                    patch.object(reply, 'slack_call', side_effect=fake_slack_call):
                out1, out2, out3 = io.StringIO(), io.StringIO(), io.StringIO()
                with redirect_stdout(out1):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--interim', 'ack', '--text-file', str(interim_file)])
                with redirect_stdout(out2):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--interim', 'ack', '--text-file', str(interim_file)])
                with redirect_stdout(out3):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--text-file', str(final_file)])

            r1 = json.loads(out1.getvalue())
            r2 = json.loads(out2.getvalue())
            r3 = json.loads(out3.getvalue())
            self.assertFalse(r1['duplicate'])
            self.assertEqual(r1['interim'], 'ack')
            self.assertNotIn('session_status', r1)
            self.assertTrue(r2['duplicate'])
            self.assertEqual(r2['message_ts'], r1['message_ts'])
            self.assertFalse(r3['duplicate'])
            self.assertNotEqual(r3['message_ts'], r1['message_ts'])
            self.assertEqual(r3['session_status'], 'active')
            self.assertEqual(r3['supplement_reactions'], [{'comment_id': self.sup_id, 'queued_reaction': 'already_absent'}])

    def test_progress_card_updates_in_place_and_auto_deletes_before_final_reply_with_coalesced_cleanup(self):
        coalesced_id = '33333333-3333-4333-8333-333333333333'
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'
            config = {
                **CONFIG,
                'workspaceId': 'W1',
                'projectId': 'P1',
                'serverUrl': 'https://multica.example',
                'queuedReaction': {'name': 'hourglass_flowing_sand', 'userId': 'U1', 'tokenEnv': 'SLACK_USER_TOKEN'},
                'offlineReaction': {'name': 'zzz', 'userId': 'U1', 'tokenEnv': 'SLACK_USER_TOKEN'},
            }
            config_path.write_text(json.dumps(config))
            final_file = Path(directory) / 'final.md'
            final_file.write_text('审查完毕，无阻塞问题。')

            api_calls = []
            sent_blocks = []

            def fake_slack_call(token, method, payload=None, query=None, opener=None, timeout=20):
                api_calls.append((method, payload, query))
                if method == 'conversations.replies' and query and query.get('limit') == '1':
                    return {'ok': True, 'messages': [{'ts': EVENT['threadTs']}]}
                if method == 'chat.postMessage':
                    bid = payload['blocks'][-1]['block_id']
                    if bid.startswith('relay-progress-'):
                        return {'ok': True, 'channel': 'C1', 'ts': '199.000001'}
                    sent_blocks.append(bid)
                    return {'ok': True, 'channel': 'C1', 'ts': '200.000009'}
                if method == 'chat.update':
                    return {'ok': True, 'channel': 'C1', 'ts': payload['ts']}
                if method == 'chat.delete':
                    return {'ok': True}
                if method == 'conversations.replies':
                    return {
                        'ok': True,
                        'messages': [{'ts': '200.000009', 'blocks': [{'type': 'context', 'block_id': bid}]} for bid in sent_blocks],
                    }
                if method == 'auth.test':
                    return {'ok': True, 'team_id': 'T1', 'user_id': 'U1'}
                if method == 'reactions.get':
                    return {'ok': True, 'channel': 'C1', 'message': {'ts': query['timestamp'], 'reactions': []}}
                raise AssertionError(f'unexpected slack method: {method}')

            run_row = {
                'id': self.run_id,
                'issue_id': 'I1',
                'workspace_id': 'W1',
                'status': 'running',
                'trigger_comment_id': None,
                'coalesced_comment_ids': [coalesced_id],
                'supplement_comment_ids': [self.sup_id],
            }
            folded_env = {'eventPayload': {**EVENT, 'messageTs': '150.000001'}}

            with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'user', 'MULTICA_TASK_ID': self.run_id}), \
                    patch.object(reply, 'multica_json', return_value=[run_row]), \
                    patch.object(reply, 'collect_run_context', return_value=None), \
                    patch.object(reply, 'read_source', return_value={'eventPayload': {**EVENT, 'messageTs': '100.000001'}}), \
                    patch.object(reply, 'read_reply_source', return_value=(folded_env, 'relay')), \
                    patch.object(reply, 'slack_call', side_effect=fake_slack_call):
                p1, p2, fin = io.StringIO(), io.StringIO(), io.StringIO()
                with redirect_stdout(p1):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--progress', '耗时 >1 分钟：检查 slack_reply.py…'])
                with redirect_stdout(p2):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--progress', '正在核对 A -> B 跨仓调用链…'])
                with redirect_stdout(fin):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--text-file', str(final_file)])

            self.assertEqual(json.loads(p1.getvalue())['action'], 'posted')
            self.assertEqual(json.loads(p2.getvalue())['action'], 'updated')
            final_res = json.loads(fin.getvalue())
            self.assertEqual(final_res['message_ts'], '200.000009')
            self.assertEqual(final_res['offline_reaction'], 'already_absent')
            # Verify order: postMessage(progress) -> chat.update(progress) -> chat.delete(progress) -> postMessage(final)
            chat_methods = [m for m, _, _ in api_calls if m.startswith('chat.')]
            self.assertEqual(chat_methods, ['chat.postMessage', 'chat.update', 'chat.delete', 'chat.postMessage'])
            # Both coalesced and supplement comment IDs were cleaned
            self.assertEqual([item['comment_id'] for item in final_res['supplement_reactions']], [coalesced_id, self.sup_id])

    def test_unmocked_read_reply_source_resolves_nested_coalesced_and_steer_fallback_child_comments(self):
        cfg = {
            **CONFIG,
            'workspaceId': 'W1',
            'projectId': 'P1',
            'serverUrl': 'https://multica.example',
            'agentId': 'A1',
        }
        steered_id = '44444444-4444-4444-8444-444444444444'
        fallback_id = '55555555-5555-4555-8555-555555555555'
        steered_payload = {'eventPayload': {**EVENT, 'messageTs': '188.000001'}}
        issue_doc = {
            'workspace_id': 'W1',
            'project_id': 'P1',
            'assignee_type': 'agent',
            'assignee_id': 'A1',
            'description': '<!-- relay-thread:root -->\n' + json.dumps({'eventPayload': EVENT}),
        }
        nested_tree = [
            {
                'id': steered_id,
                'issue_id': 'I1',
                'author_type': 'member',
                'content': '<!-- relay-message:steered -->\n' + json.dumps(steered_payload),
                'replies': [
                    {
                        'id': fallback_id,
                        'issue_id': 'I1',
                        'parent_id': steered_id,
                        'author_type': 'member',
                        'content': f'<!-- relay-steer-fallback:{steered_id} -->\n[@Agent](mention://agent/A1) wake up',
                    },
                ],
            },
        ]

        def runner(command, **_kwargs):
            if 'get' in command:
                return subprocess.CompletedProcess(command, 0, json.dumps(issue_doc), '')
            if '--tail' in command:
                # Simulate --tail 0 returning only the thread root without nested replies
                root_only = [{k: v for k, v in nested_tree[0].items() if k != 'replies'}]
                return subprocess.CompletedProcess(command, 0, json.dumps(root_only), '')
            return subprocess.CompletedProcess(command, 0, json.dumps(nested_tree), '')

        env_resolved, kind = reply.read_reply_source(cfg, 'I1', fallback_id, runner)
        self.assertEqual(kind, 'relay')
        self.assertEqual(env_resolved['eventPayload']['messageTs'], '188.000001')

    def test_current_run_advances_to_undelivered_steered_supplement_and_cleans_task_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'
            config_path.write_text(json.dumps({
                **CONFIG,
                'workspaceId': 'W1',
                'projectId': 'P1',
                'serverUrl': 'https://multica.example',
                'agentId': 'A1',
            }))
            t1_file = Path(directory) / 't1.txt'
            t2_file = Path(directory) / 't2.txt'
            t1_file.write_text('first answer')
            t2_file.write_text('second steered answer')

            trig_id = '66666666-6666-4666-8666-666666666666'
            steer_id = '77777777-7777-4777-8777-777777777777'
            run_row = {
                'id': self.run_id,
                'issue_id': 'I1',
                'workspace_id': 'W1',
                'status': 'running',
                'trigger_comment_id': trig_id,
                'supplement_comment_ids': [],
            }
            envelopes = {
                trig_id: {'eventPayload': {**EVENT, 'messageTs': '110.000001'}},
                steer_id: {'eventPayload': {**EVENT, 'messageTs': '120.000001'}},
            }
            sent_blocks = []
            chat_ops = []

            def fake_slack_call(_token, method, payload=None, query=None, **_kw):
                chat_ops.append(method)
                if method == 'conversations.replies' and query and query.get('limit') == '1':
                    return {'ok': True, 'messages': [{'ts': EVENT['threadTs']}]}
                if method == 'chat.postMessage':
                    ts = f'300.00000{len(chat_ops)}'
                    sent_blocks.append((ts, payload['blocks']))
                    return {'ok': True, 'channel': 'C1', 'ts': ts}
                if method in ('chat.update', 'chat.delete'):
                    return {'ok': True, 'channel': 'C1', 'ts': payload['ts']}
                if method == 'conversations.replies':
                    return {'ok': True, 'messages': [{'ts': ts, 'blocks': b} for ts, b in sent_blocks], 'response_metadata': {'next_cursor': ''}}
                if method == 'auth.test':
                    return {'ok': True, 'user_id': 'U1', 'team_id': 'T1'}
                if method == 'reactions.get':
                    return {'ok': True, 'channel': 'C1', 'message': {'ts': query['timestamp'], 'reactions': []}}
                raise AssertionError(method)

            with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'user', 'MULTICA_TASK_ID': self.run_id}), \
                    patch.object(reply, 'multica_json', side_effect=lambda *a, **k: [run_row]), \
                    patch.object(reply, 'collect_run_context', return_value=None), \
                    patch.object(reply, 'read_source', side_effect=lambda _c, _i, cid, *_a: envelopes[cid]), \
                    patch.object(reply, 'read_reply_source', side_effect=lambda _c, _i, cid, *_a: (envelopes[cid], 'relay')), \
                    patch.object(reply, 'slack_call', side_effect=fake_slack_call):
                out1, prog_out, out2 = io.StringIO(), io.StringIO(), io.StringIO()
                with redirect_stdout(out1):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--text-file', str(t1_file)])
                self.assertFalse(json.loads(out1.getvalue())['duplicate'])

                # Now a steered follow-up arrives in the same running task, Agent posts progress then replies again via --current-run
                run_row['supplement_comment_ids'] = [steer_id]
                with redirect_stdout(prog_out):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--progress', 'working on steered'])
                with redirect_stdout(out2):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--text-file', str(t2_file)])
                res2 = json.loads(out2.getvalue())
                self.assertFalse(res2['duplicate'])
                self.assertIn('chat.delete', chat_ops)

    def test_clear_start_reaction_handles_deleted_trigger_message_and_still_cleans_supplements(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'
            config_path.write_text(json.dumps({
                **CONFIG,
                'workspaceId': 'W1',
                'projectId': 'P1',
                'serverUrl': 'https://multica.example',
                'agentId': 'A1',
                'startReaction': {'name': 'bug_eyes', 'userId': 'U1', 'tokenEnv': 'SLACK_USER_TOKEN'},
                'steerPendingReaction': {'name': 'hourglass_flowing_sand', 'userId': 'U1', 'tokenEnv': 'SLACK_USER_TOKEN'},
            }))
            steer_id = '88888888-8888-4888-8888-888888888888'
            run_row = {
                'id': self.run_id,
                'issue_id': 'I1',
                'workspace_id': 'W1',
                'status': 'running',
                'trigger_comment_id': None,
                'supplement_comment_ids': [steer_id],
            }
            root_env = {'schemaVersion': 7, 'eventPayload': {**EVENT, 'messageTs': '100.000001'}}
            steer_env = {'schemaVersion': 7, 'eventPayload': {**EVENT, 'messageTs': '120.000001'}}
            removed = []
            steer_reaction_present = [True]

            def fake_opener(request, timeout=20):
                url = request.full_url
                if 'auth.test' in url:
                    raw = {'ok': True, 'user_id': 'U1', 'team_id': 'T1'}
                elif 'reactions.get' in url and 'timestamp=100.000001' in url:
                    raw = {'ok': False, 'error': 'message_not_found'}
                elif 'reactions.get' in url and 'timestamp=120.000001' in url:
                    reactions = [{'name': 'bug_eyes', 'users': ['U1']}] if steer_reaction_present[0] else []
                    raw = {'ok': True, 'channel': 'C1', 'message': {'ts': '120.000001', 'reactions': reactions}}
                elif 'reactions.remove' in url:
                    body = json.loads(request.data.decode())
                    removed.append((body['timestamp'], body['name']))
                    steer_reaction_present[0] = False
                    raw = {'ok': True}
                else:
                    raise AssertionError(url)

                class Resp:
                    headers = {}
                    def __enter__(self): return io.StringIO(json.dumps(raw))
                    def __exit__(self, *a): return False
                return Resp()

            with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'user', 'MULTICA_TASK_ID': self.run_id}), \
                    patch.object(reply, 'multica_json', return_value=[run_row]), \
                    patch.object(reply, 'read_source', return_value=root_env), \
                    patch.object(reply, 'read_reply_source', return_value=(steer_env, 'relay')):
                out = io.StringIO()
                with redirect_stdout(out):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1',
                                '--current-run', '--clear-start-reaction'], opener=fake_opener)
                res = json.loads(out.getvalue())
                self.assertTrue(res['ok'])
                self.assertEqual(res['action'], 'already_absent')
                self.assertEqual(res['reason'], 'message_not_found')
                self.assertIn(('120.000001', 'bug_eyes'), removed)

    def test_render_footer_never_leaks_model_when_excluded_and_progress_stays_clean(self):
        snapshot = {
            'type': 'slack_reply_context', 'source': 'agent_config',
            'status': 'available', 'agentId': 'A1', 'model': 'gemini-4-hydrogen-medium',
            'serviceTier': None,
        }
        envelope = {'eventPayload': EVENT, 'replyContext': snapshot}
        cfg_notes = {
            **CONFIG,
            'defaultNotes': ['脑子在线', '小 P 的脑子'],
            'footerStats': ['time'],
        }
        footer = reply.render_footer(cfg_notes, envelope)
        self.assertNotIn('gemini-4-hydrogen-medium', footer)
        self.assertTrue(any(label in footer for label in cfg_notes['defaultNotes']))
        # Progress card uses only displayName and never appends defaultNotes.
        progress = reply.render_progress_payload(cfg_notes, envelope, '正在查日志', 'relay-progress-1')
        self.assertEqual(progress['blocks'][-1]['elements'][0]['text'], CONFIG['displayName'])

    def test_progress_card_shared_across_delegated_runs_on_same_issue(self):
        run1 = '11111111-1111-4111-8111-111111111111'
        run2 = '22222222-2222-4222-8222-222222222222'
        run3 = '33333333-3333-4333-8333-333333333333'
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'
            config_path.write_text(json.dumps({
                **CONFIG, 'workspaceId': 'W1', 'projectId': 'P1',
                'serverUrl': 'https://multica.example', 'agentId': 'A1',
            }))
            final_file = Path(directory) / 'final.md'
            final_file.write_text('全部审完了。')
            ops = []
            sent_blocks = []

            def fake_slack(_token, method, payload=None, query=None, **_kw):
                ops.append(method)
                if method == 'conversations.replies' and query and query.get('limit') == '1':
                    return {'ok': True, 'messages': [{'ts': EVENT['threadTs']}]}
                if method == 'chat.postMessage':
                    bid = payload['blocks'][-1]['block_id']
                    if bid.startswith('relay-progress-'):
                        return {'ok': True, 'channel': 'C1', 'ts': '199.000001'}
                    sent_blocks.append(bid)
                    return {'ok': True, 'channel': 'C1', 'ts': '200.000009'}
                if method in ('chat.update', 'chat.delete'):
                    return {'ok': True, 'channel': 'C1', 'ts': payload['ts']}
                if method == 'conversations.replies':
                    return {
                        'ok': True,
                        'messages': [{'ts': '200.000009', 'blocks': [{'type': 'context', 'block_id': b}]} for b in sent_blocks],
                    }
                if method == 'auth.test':
                    return {'ok': True, 'team_id': 'T1', 'user_id': 'U1'}
                if method == 'reactions.get':
                    return {'ok': True, 'channel': 'C1', 'message': {'ts': query['timestamp'], 'reactions': []}}
                raise AssertionError(method)

            env = {'eventPayload': {**EVENT, 'messageTs': '100.000001'}}
            for idx, rid in enumerate((run1, run2), 1):
                run_row = {'id': rid, 'issue_id': 'I1', 'workspace_id': 'W1', 'status': 'running', 'trigger_comment_id': None}
                with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'user', 'MULTICA_TASK_ID': rid}), \
                        patch.object(reply, 'multica_json', return_value=[run_row]), \
                        patch.object(reply, 'read_source', return_value=env), \
                        patch.object(reply, 'slack_call', side_effect=fake_slack):
                    out = io.StringIO()
                    with redirect_stdout(out):
                        reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--progress', f'step {idx}'])
                    self.assertEqual(json.loads(out.getvalue())['action'], 'posted' if idx == 1 else 'updated')

            run_row3 = {'id': run3, 'issue_id': 'I1', 'workspace_id': 'W1', 'status': 'running', 'trigger_comment_id': None}
            with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'user', 'MULTICA_TASK_ID': run3}), \
                    patch.object(reply, 'multica_json', return_value=[run_row3]), \
                    patch.object(reply, 'collect_run_context', return_value=None), \
                    patch.object(reply, 'read_source', return_value=env), \
                    patch.object(reply, 'slack_call', side_effect=fake_slack):
                fin = io.StringIO()
                with redirect_stdout(fin):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--current-run', '--text-file', str(final_file)])
                self.assertEqual(json.loads(fin.getvalue())['message_ts'], '200.000009')

            chat_ops = [m for m in ops if m.startswith('chat.')]
            self.assertEqual(chat_ops, ['chat.postMessage', 'chat.update', 'chat.delete', 'chat.postMessage'])

    def test_stale_reply_gate_blocks_until_acknowledged_without_locking_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / 'config.json'
            config_path.write_text(json.dumps({
                **CONFIG, 'workspaceId': 'W1', 'projectId': 'P1',
                'serverUrl': 'https://multica.example', 'agentId': 'A1',
                'staleReplyGate': True,
                'startReaction': {'name': 'bug_eyes', 'userId': 'U_OWNER', 'tokenEnv': 'SLACK_USER_TOKEN'},
            }))
            text_file = Path(directory) / 'reply.md'
            text_file.write_text('这是延迟回复')
            env = {'eventPayload': {**EVENT, 'threadTs': '100.000001', 'messageTs': '100.000002', 'senderUserId': 'U_PEER'}}

            posted = []
            thread_messages = [
                {'ts': '100.000001', 'user': 'U_ROOT', 'text': 'root'},
                {'ts': '100.000002', 'user': 'U_PEER', 'text': 'ping'},
                {'ts': '100.000005', 'user': 'U_OWNER', 'text': '我来答了'},
            ]

            def fake_slack(_token, method, payload=None, query=None, **_kw):
                if method == 'conversations.replies' and query and query.get('limit') == '1':
                    return {'ok': True, 'messages': [{'ts': '100.000001'}]}
                if method == 'conversations.replies' and query and query.get('limit') == '200' and query.get('oldest') in ('100.000002', '100.000005'):
                    return {'ok': True, 'messages': thread_messages, 'has_more': False}
                if method == 'chat.postMessage':
                    posted.append(payload)
                    return {'ok': True, 'channel': 'C1', 'ts': '200.000001'}
                if method == 'conversations.replies':
                    bid = posted[-1]['blocks'][-1]['block_id']
                    return {'ok': True, 'messages': [{'ts': '200.000001', 'blocks': [{'type': 'context', 'block_id': bid}]}]}
                raise AssertionError((method, query))

            with patch.dict(os.environ, {'SLACK_USER_TOKEN': 'user'}), \
                    patch.object(reply, 'read_source', return_value=env), \
                    patch.object(reply, 'slack_call', side_effect=fake_slack):
                with self.assertRaises(reply.StaleThreadError) as ctx:
                    reply.main(['--config', str(config_path), '--issue-id', 'I1', '--text-file', str(text_file)])
                self.assertEqual(ctx.exception.reason, 'owner_replied')
                self.assertEqual(ctx.exception.latest_ts, '100.000005')
                self.assertEqual(len(posted), 0)

                # Because delivery was not locked, re-running with --ack-thread-ts 100.000005 succeeds.
                out = io.StringIO()
                with redirect_stdout(out):
                    reply.main(['--config', str(config_path), '--issue-id', 'I1',
                                '--text-file', str(text_file), '--ack-thread-ts', '100.000005'])
                res = json.loads(out.getvalue())
                self.assertTrue(res['ok'])
                self.assertEqual(res['message_ts'], '200.000001')
                self.assertEqual(len(posted), 1)

    def test_stale_reply_gate_variants_sender_deleted_folded_and_relay_exclusion(self):
        cfg = {
            **CONFIG,
            'staleReplyGate': True,
            'startReaction': {'name': 'bug_eyes', 'userId': 'U_OWNER', 'tokenEnv': 'SLACK_USER_TOKEN'},
        }
        env = {'eventPayload': {**EVENT, 'threadTs': '100.000001', 'messageTs': '100.000002', 'senderUserId': 'U_PEER'}}

        # 1. Relay messages and folded supplements are ignored.
        msgs_safe = [
            {'ts': '100.000001', 'user': 'U_ROOT', 'text': 'root'},
            {'ts': '100.000002', 'user': 'U_PEER', 'text': 'ping'},
            {'ts': '100.000003', 'user': 'U_OWNER', 'blocks': [{'type': 'context', 'block_id': 'relay-delivery-abc'}]},
            {'ts': '100.000004', 'user': 'U_PEER', 'text': 'steered follow-up'},
        ]
        with patch.object(reply, 'slack_call', return_value={'ok': True, 'messages': msgs_safe, 'has_more': False}):
            reply.check_thread_freshness('tok', cfg, env, folded_message_ts={'100.000004'})

        # 2. Unfolded sender follow-up blocks with sender_updated.
        with patch.object(reply, 'slack_call', return_value={'ok': True, 'messages': msgs_safe, 'has_more': False}):
            with self.assertRaises(reply.StaleThreadError) as ctx:
                reply.check_thread_freshness('tok', cfg, env)
            self.assertEqual(ctx.exception.reason, 'sender_updated')
            self.assertEqual(ctx.exception.latest_ts, '100.000004')

        # 3. Deleted trigger message blocks with trigger_deleted until acknowledged.
        msgs_deleted = [
            {'ts': '100.000001', 'user': 'U_ROOT', 'text': 'root'},
            {'ts': '100.000002', 'subtype': 'tombstone', 'text': 'This message was deleted.'},
        ]
        with patch.object(reply, 'slack_call', return_value={'ok': True, 'messages': msgs_deleted, 'has_more': False}):
            with self.assertRaises(reply.StaleThreadError) as ctx:
                reply.check_thread_freshness('tok', cfg, env)
            self.assertEqual(ctx.exception.reason, 'trigger_deleted')
            reply.check_thread_freshness('tok', cfg, env, ack_thread_ts='100.000002')


class ActionReceiptFooterTests(unittest.TestCase):
    base_cfg = {
        **CONFIG,
        'displayName': ':bot: 小 P',
        'footerStats': ['time'],
        'icons': {'github': ':gh:', 'multica': ':mc:'},
        'defaultNotes': ['脑子在线', '边摸鱼边想的'],
        'modelAliases': {'gemini-4-hydrogen-medium': 'Gemini 4'},
        'showModelChannels': ['D09SELF01'],
    }

    def write_json(self, directory, name, payload):
        path = Path(directory) / name
        path.write_text(json.dumps(payload))
        return path

    def test_inline_groups_same_repo_prs_with_states_and_truncates_standalone_branches(self):
        github = {
            'version': 1,
            'pullRequests': [
                {'repository': 'org/moego-infra-cloud', 'number': 324,
                 'url': 'https://github.com/org/moego-infra-cloud/pull/324', 'state': 'approved'},
                {'repository': 'org/moego-infra-cloud', 'number': 333,
                 'url': 'https://github.com/org/moego-infra-cloud/pull/333', 'state': 'APPROVED'},
                {'repository': 'org/moego-infra-cloud', 'number': 344,
                 'url': 'https://github.com/org/moego-infra-cloud/pull/344', 'state': 'commented'},
                {'repository': 'org/moego-bff', 'number': 812,
                 'url': 'https://github.com/org/moego-bff/pull/812'},
                {'repository': 'org/moego-bff', 'number': 815,
                 'url': 'https://github.com/org/moego-bff/pull/815', 'state': 'draft'},
                {'repository': 'org/moego-ai-platform', 'number': 518,
                 'url': 'https://github.com/org/moego-ai-platform/pull/518', 'state': 'merged'},
            ],
            'branches': [
                {'repository': 'org/retellai-agent', 'branch': 'wip/ai-340-bd-vaccine-edge-repro'},
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            gh_path = self.write_json(directory, 'gh.json', github)
            rows = reply.github_footers(gh_path, self.base_cfg)
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0],
            ':gh: moego-infra-cloud '
            '<https://github.com/org/moego-infra-cloud/pull/324|#324>✓ '
            '<https://github.com/org/moego-infra-cloud/pull/333|#333>✓ '
            '<https://github.com/org/moego-infra-cloud/pull/344|#344>💬 · '
            'moego-bff <https://github.com/org/moego-bff/pull/812|#812> '
            '<https://github.com/org/moego-bff/pull/815|#815> (draft) · '
            'moego-ai-platform <https://github.com/org/moego-ai-platform/pull/518|#518>⤴ · '
            'retellai-agent `wip/ai-340-bd-vaccine-e…`',
        )

    def test_inline_action_receipt_uses_note_and_shows_model_alias_only_in_configured_channels(self):
        run_data = {
            'version': 1, 'issue_id': 'I1', 'run_id': 'R1',
            'issue_identifier': 'PERF-482', 'issue_url': 'https://multica.example/perf/issues/I1',
            'statistics': {
                'duration_seconds': 166, 'model': 'gemini-4-hydrogen-medium',
                'model_source': 'agent_config', 'tools': 14, 'skills': 2,
            },
        }
        gh_data = {
            'version': 1,
            'pullRequests': [{'repository': 'org/moego-infra-cloud', 'number': 324,
                              'url': 'https://github.com/org/moego-infra-cloud/pull/324', 'state': 'approved'}],
        }
        with tempfile.TemporaryDirectory() as directory:
            run_ctx = reply.parse_run_context(self.write_json(directory, 'run.json', run_data), 'I1', 'R1')
            gh_rows = reply.github_footers(self.write_json(directory, 'gh.json', gh_data), self.base_cfg)

        # Group channel: hides real model, keeps 2 context blocks with relay-delivery on the bottom block.
        marker = 'relay-delivery-' + 'a' * 64
        group_res = reply.render_reply(
            self.base_cfg, {'eventPayload': EVENT}, '已审完。',
            delivery_block_id=marker, github_rows=gh_rows, run_context=run_ctx,
            action_note='核完 3 个 PR 的 Terraform plan',
        )
        self.assertEqual(len(group_res['blocks']), 3)
        self.assertEqual(group_res['blocks'][1]['type'], 'context')
        self.assertEqual(group_res['blocks'][1]['elements'][0]['text'],
                         ':gh: moego-infra-cloud <https://github.com/org/moego-infra-cloud/pull/324|#324>✓')
        self.assertEqual(group_res['blocks'][2]['block_id'], marker)
        self.assertEqual(
            group_res['blocks'][2]['elements'][0]['text'],
            ':bot: 小 P · 2m 46s · 核完 3 个 PR 的 Terraform plan · <https://multica.example/perf/issues/I1|PERF-482>',
        )

        # Self-DM channel: additionally displays model alias before action note.
        dm_env = {'eventPayload': {**EVENT, 'channelId': 'D09SELF01'}}
        dm_res = reply.render_reply(
            self.base_cfg, dm_env, '已审完。',
            delivery_block_id=marker, github_rows=gh_rows, run_context=run_ctx,
            action_note='翻了 Datadog + T2 表',
        )
        self.assertEqual(
            dm_res['blocks'][-1]['elements'][0]['text'],
            ':bot: 小 P · 2m 46s · Gemini 4 · 翻了 Datadog + T2 表 · <https://multica.example/perf/issues/I1|PERF-482>',
        )

    def test_inline_short_chat_collapses_duration_and_issue_link_and_falls_back_to_default_notes(self):
        run_data = {
            'version': 1, 'issue_id': 'I1', 'run_id': 'R_CHAT',
            'issue_identifier': 'PERF-475', 'issue_url': 'https://multica.example/perf/issues/I1',
            'statistics': {
                'duration_seconds': 14, 'model': 'gemini-4-hydrogen-medium',
                'model_source': 'agent_config', 'tools': 0, 'skills': 0,
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            run_ctx = reply.parse_run_context(self.write_json(directory, 'run.json', run_data), 'I1', 'R_CHAT')

        res = reply.render_reply(self.base_cfg, {'eventPayload': EVENT}, '哈哈收到', run_context=run_ctx)
        footer = res['blocks'][-1]['elements'][0]['text']
        self.assertEqual(len(res['blocks']), 2)
        self.assertNotIn('14s', footer)
        self.assertNotIn('PERF-475', footer)
        self.assertNotIn('Gemini 4', footer)
        self.assertNotIn('gemini-4-hydrogen-medium', footer)
        self.assertTrue(footer.endswith('· <https://multica.example/perf/issues/I1|:mc:>'))
        self.assertTrue(any(label in footer for label in self.base_cfg['defaultNotes']))

        # No run_context fallback still uses defaultNotes without exposing any model.
        res_fallback = reply.render_reply(self.base_cfg, {'eventPayload': EVENT}, '哈哈收到')
        fb_footer = res_fallback['blocks'][-1]['elements'][0]['text']
        self.assertTrue(any(label in fb_footer for label in self.base_cfg['defaultNotes']))
        self.assertNotIn('gemini', fb_footer)

        # When compactShortChat is disabled, duration and full identifier remain visible.
        full_cfg = {**self.base_cfg, 'compactShortChat': False}
        res_full = reply.render_reply(full_cfg, {'eventPayload': EVENT}, '哈哈收到', run_context=run_ctx)
        self.assertIn('14s', res_full['blocks'][-1]['elements'][0]['text'])
        self.assertIn('<https://multica.example/perf/issues/I1|PERF-475>', res_full['blocks'][-1]['elements'][0]['text'])

    def test_action_note_sanitization_truncation_and_rejection(self):
        self.assertIsNone(reply.normalize_action_note(None))
        self.assertIsNone(reply.normalize_action_note('   \t  '))
        self.assertEqual(reply.normalize_action_note('  翻了   Datadog & T2 日志  '), '翻了 Datadog &amp; T2 日志')
        long_note = '这是一段超过三十六个字符的动作收据说明文本用于测试自动截断行为是否正常工作哦'
        truncated = reply.normalize_action_note(long_note)
        self.assertEqual(len(truncated), reply.MAX_ACTION_NOTE_LEN)
        self.assertTrue(truncated.endswith('…'))
        for bad in ('<@U123>', '<!here>', 'line1\nline2', 'a\u2028b', 'a|b', '`code`', 'https://evil.test'):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'invalid_action_note'):
                reply.normalize_action_note(bad)

    def test_edge_cases_closed_pr_priority_note_fallback_and_config_errors_surface(self):
        # 1. Closed PR state + branches=None + PR/branch deduplication before 8-item cap.
        with tempfile.TemporaryDirectory() as directory:
            gh_path = self.write_json(directory, 'gh.json', {
                'version': 1,
                'pullRequests': [
                    {'repository': 'org/repo', 'branch': f'b{i}', 'number': i,
                     'url': f'https://github.com/org/repo/pull/{i}',
                     'state': 'closed' if i == 1 else 'approved'}
                    for i in range(1, 6)
                ],
                'branches': [{'repository': 'org/repo', 'branch': f'b{i}'} for i in range(1, 6)],
            })
            rows = reply.github_footers(gh_path, self.base_cfg)
            self.assertIn('#1> (closed)', rows[0])
            self.assertNotIn('`b1`', rows[0])

            gh_null_branches = self.write_json(directory, 'gh2.json', {
                'version': 1, 'pullRequests': [], 'branches': None,
            })
            self.assertEqual(reply.github_footers(gh_null_branches, self.base_cfg), [])

            # 2. Priority tier preserves ⚡ Fast with --note and avoids duplicating it in showModelChannels.
            run_data = {
                'version': 1, 'issue_id': 'I1', 'run_id': 'R_FAST',
                'statistics': {
                    'duration_seconds': 0, 'model': 'gemini-4-hydrogen-medium',
                    'model_source': 'agent_config', 'service_tier': 'priority',
                    'service_tier_source': 'agent_config', 'tools': 0, 'skills': 1,
                },
            }
            run_ctx = reply.parse_run_context(self.write_json(directory, 'run.json', run_data), 'I1', 'R_FAST')
            # Group channel with 'model' off: no model and no ⚡ Fast; with 'model' on: shows aliased model ⚡ Fast once.
            res_group = reply.render_reply(self.base_cfg, {'eventPayload': EVENT}, 'ok',
                                           run_context=run_ctx, action_note='翻了日志')
            group_footer = res_group['blocks'][-1]['elements'][0]['text']
            self.assertIn('翻了日志', group_footer)
            self.assertNotIn('⚡ Fast', group_footer)
            self.assertNotIn('0s', group_footer)
            res_group_model = reply.render_reply({**self.base_cfg, 'footerStats': ['time', 'model']},
                                                 {'eventPayload': EVENT}, 'ok',
                                                 run_context=run_ctx, action_note='翻了日志')
            self.assertIn('Gemini 4 ⚡ Fast · 翻了日志', res_group_model['blocks'][-1]['elements'][0]['text'])
            # Self-DM channel: model alias carries ⚡ Fast once, note does not duplicate it.
            res_dm = reply.render_reply(self.base_cfg, {'eventPayload': {**EVENT, 'channelId': 'D09SELF01'}},
                                        'ok', run_context=run_ctx, action_note='翻了日志')
            dm_footer = res_dm['blocks'][-1]['elements'][0]['text']
            self.assertIn('Gemini 4 ⚡ Fast · 翻了日志', dm_footer)
            self.assertEqual(dm_footer.count('⚡ Fast'), 1)
            # When 'skills' is shown and skills=1, do not treat as short chat (keep 0s duration).
            skills_cfg = {**self.base_cfg, 'footerStats': ['time', 'skills']}
            res_skills = reply.render_reply(skills_cfg, {'eventPayload': EVENT}, 'ok', run_context=run_ctx)
            self.assertIn('0s', res_skills['blocks'][-1]['elements'][0]['text'])
            self.assertIn('1 skills', res_skills['blocks'][-1]['elements'][0]['text'])

            # 3. Self-collected context still surfaces invalid config errors.
            bad_cfg_path = self.write_json(directory, 'bad_cfg.json', {
                **CONFIG, 'workspaceId': 'W1', 'projectId': 'P1',
                'serverUrl': 'https://multica.test', 'showModelChannels': ['bad-chan'],
            })
            text_path = Path(directory) / 'body.md'
            text_path.write_text('hello')
            collected_dir = Path(directory) / 'collected'
            collected_dir.mkdir()
            collected_run = self.write_json(collected_dir, 'run.json', run_data)
            with patch.object(reply, 'resolve_current_run', return_value=(None, False, [])), \
                    patch.object(reply, 'collect_run_context', return_value=str(collected_run)), \
                    patch.object(reply, 'read_source', return_value={'eventPayload': EVENT}), \
                    patch.dict(os.environ, {'MULTICA_TASK_ID': 'R_FAST'}):
                with self.assertRaisesRegex(ValueError, 'invalid_show_model_channels'):
                    reply.main(['--config', str(bad_cfg_path), '--issue-id', 'I1',
                                '--current-run', '--text-file', str(text_path), '--dry-run'])

            # 4. Whitespace-only --note on --clear-start-reaction is still rejected.
            with self.assertRaisesRegex(ValueError, 'invalid_cleanup_arguments'):
                reply.main(['--config', str(bad_cfg_path), '--issue-id', 'I1',
                            '--clear-start-reaction', '--note', '   '])

    def test_rejects_invalid_github_state_and_footer_config_values(self):
        with tempfile.TemporaryDirectory() as directory:
            bad_gh = self.write_json(directory, 'gh.json', {
                'version': 1,
                'pullRequests': [{'repository': 'org/repo', 'number': 1,
                                  'url': 'https://github.com/org/repo/pull/1', 'state': 'hacked'}],
            })
            with self.assertRaisesRegex(ValueError, 'invalid_github_context'):
                reply.github_footers(bad_gh, self.base_cfg)
        with self.assertRaisesRegex(ValueError, 'invalid_show_model_channels'):
            reply.should_show_model({'showModelChannels': ['not-a-channel']}, 'C1')
        with self.assertRaisesRegex(ValueError, 'invalid_model_aliases'):
            reply.model_alias({'modelAliases': {'m': '<@U1>'}}, 'm')
        with self.assertRaisesRegex(ValueError, 'invalid_default_notes'):
            reply.default_note({'defaultNotes': ['<!here>']}, 'R1')
        with self.assertRaisesRegex(ValueError, 'invalid_default_notes'):
            reply.default_note({'defaultNotes': []}, 'R1')

    def test_main_dry_run_supports_note_and_rejects_note_on_cleanup(self):
        envelope = {'eventPayload': {**EVENT, 'messageTs': '101.000001'}}
        cfg = {**self.base_cfg, 'workspaceId': 'W1', 'projectId': 'P1', 'serverUrl': 'https://multica.test'}
        run_data = {
            'version': 1, 'issue_id': 'I1', 'run_id': 'R1',
            'issue_identifier': 'PERF-482', 'issue_url': 'https://multica.example/perf/issues/I1',
            'statistics': {'duration_seconds': 95, 'model': 'gemini-4-hydrogen-medium',
                           'model_source': 'agent_config', 'tools': 4},
        }
        gh_data = {
            'version': 1,
            'pullRequests': [{'repository': 'org/repo', 'number': 9,
                              'url': 'https://github.com/org/repo/pull/9', 'state': 'approved'}],
        }
        with tempfile.TemporaryDirectory() as directory:
            cfg_path = self.write_json(directory, 'cfg.json', cfg)
            run_path = self.write_json(directory, 'run.json', run_data)
            gh_path = self.write_json(directory, 'gh.json', gh_data)
            text_path = Path(directory) / 'body.md'
            text_path.write_text('已处理完。')
            out = io.StringIO()
            with patch.object(reply, 'read_source', return_value=envelope), \
                    patch.dict(os.environ, {'MULTICA_TASK_ID': 'R1'}), redirect_stdout(out):
                reply.main(['--config', str(cfg_path), '--issue-id', 'I1', '--text-file', str(text_path),
                            '--run-context-file', str(run_path), '--github-context-file', str(gh_path),
                            '--note', '审完 #9 并跑通单测', '--dry-run'])
            payload = json.loads(out.getvalue())
            self.assertEqual(payload['blocks'][-2]['elements'][0]['text'],
                             ':gh: repo <https://github.com/org/repo/pull/9|#9>✓')
            self.assertEqual(payload['blocks'][-1]['elements'][0]['text'],
                             ':bot: 小 P · 1m 35s · 审完 #9 并跑通单测 · <https://multica.example/perf/issues/I1|PERF-482>')
            with self.assertRaisesRegex(ValueError, 'invalid_cleanup_arguments'):
                reply.main(['--config', str(cfg_path), '--issue-id', 'I1',
                            '--clear-start-reaction', '--note', 'bad'])

    def test_render_reply_normalizes_cjk_bold_outside_code_and_urls(self):
        envelope = {'eventPayload': {**EVENT, 'messageTs': '101.000001'}}
        source = (
            '🧪 **[After｜v21]**（全角括号外贴）：**结论**：中文**全角括号（P0）**紧贴与引用**“重点”**紧贴保持原样\n'
            '- 中文**半角括号 (P0)**紧贴、：**[P0]**（外贴全角）、价格**$50**起、进度**100%**完成、查看**`slack-reply.py` 配置**说明、**`slack-reply.py`**：说明\n'
            '- 结论：**通过**/未通过、支持 **Bot**/**User** 切换、请检查 **/tmp/a.json** 文件、请执行 **/invite @bot** 邀请、中文**/invite @bot**说明、修改了 **skills/moe-slack/**目录\n'
            '- 状态 API/**[P0]** 与 PR/**#9**紧贴、请检查**.env**文件、请检查 **.env**（本地）并确认**[P0]**无误\n'
            '- 保留 cache/**，**结论**：已修复**加粗**；检查 src/**/a.ts，详见 https://github.com/org/repo/pull/9（请确认**[P0]**无误）\n'
            '- 匹配**/*.ts、匹配 **/Makefile 并确认**结论**、cache/**、请求/**[P0]**紧贴、保留已转义 \\*\\*字面星号\\*\\*\n'
            '- 保留 [**#9**](https://github.com/org/repo/pull/9?x=**(不改)**紧贴) 与 `中文**(不改)**紧贴`、https://github.com/org/repo/**\n'
            '```markdown\n'
            '代码块内**(不改)**紧贴 cache/**\n'
            '```'
        )
        expected = (
            '🧪 **[After｜v21]** （全角括号外贴）：**结论**：中文**全角括号（P0）**紧贴与引用**“重点”**紧贴保持原样\n'
            '- 中文**半角括号 (P0)** 紧贴、： **[P0]** （外贴全角）、价格 **$50**起、进度**100%** 完成、查看 **`slack-reply.py` 配置**说明、 **`slack-reply.py`** ：说明\n'
            '- 结论：**通过**/未通过、支持 **Bot**/**User** 切换、请检查 **/tmp/a.json** 文件、请执行 **/invite @bot** 邀请、中文 **/invite @bot**说明、修改了 **skills/moe-slack/** 目录\n'
            '- 状态 API/**[P0]** 与 PR/**#9**紧贴、请检查 **.env**文件、请检查 **.env**（本地）并确认 **[P0]** 无误\n'
            '- 保留 cache/\\*\\*，**结论**：已修复**加粗**；检查 src/\\*\\*/a.ts，详见 https://github.com/org/repo/pull/9（请确认 **[P0]** 无误）\n'
            '- 匹配\\*\\*/*.ts、匹配 \\*\\*/Makefile 并确认**结论**、cache/\\*\\*、请求/**[P0]** 紧贴、保留已转义 \\*\\*字面星号\\*\\*\n'
            '- 保留 [**#9**](https://github.com/org/repo/pull/9?x=**(不改)**紧贴) 与 `中文**(不改)**紧贴`、https://github.com/org/repo/**\n'
            '```markdown\n'
            '代码块内**(不改)**紧贴 cache/**\n'
            '```'
        )
        rendered = reply.render_reply(self.base_cfg, envelope, source)
        self.assertEqual(rendered['blocks'][0], {'type': 'markdown', 'text': expected})
        self.assertEqual(reply.render_reply(self.base_cfg, envelope, expected)['blocks'][0],
                         {'type': 'markdown', 'text': expected})

        long_raw = ('x' * 11992) + '中**(a)**'
        self.assertEqual(len(long_raw), 12000)
        fallback = reply.render_reply(self.base_cfg, envelope, long_raw)
        self.assertEqual(fallback['blocks'][0]['type'], 'section')
        self.assertTrue(fallback['blocks'][-2]['text']['text'].endswith('中**(a)**'))


class TaskEnvFileTests(unittest.TestCase):
    task_id = '11111111-2222-4333-8444-555555555555'

    def overlay(self, directory, payload):
        path = Path(directory) / 'task-env.json'
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload))
        return str(path)

    def test_active_overlay_supplies_only_the_task_id(self):
        with tempfile.TemporaryDirectory() as directory:
            environ = {'MULTICA_TASK_ENV_FILE': self.overlay(directory, {
                'active': True, 'env': {'MULTICA_TASK_ID': self.task_id, 'MULTICA_TOKEN': 'task-token'}})}
            reply.adopt_task_env_file(environ)
        self.assertEqual(environ.get('MULTICA_TASK_ID'), self.task_id)
        self.assertNotIn('MULTICA_TOKEN', environ)

    def test_process_environment_wins_over_overlay(self):
        with tempfile.TemporaryDirectory() as directory:
            environ = {'MULTICA_TASK_ID': 'from-env', 'MULTICA_TASK_ENV_FILE': self.overlay(
                directory, {'active': True, 'env': {'MULTICA_TASK_ID': self.task_id}})}
            reply.adopt_task_env_file(environ)
        self.assertEqual(environ['MULTICA_TASK_ID'], 'from-env')

    def test_inactive_missing_or_corrupt_overlay_leaves_task_id_unset(self):
        payloads = ({'active': False, 'env': {'MULTICA_TASK_ID': self.task_id}}, {'active': True}, {'active': True, 'env': {}},
                    {'active': True, 'env': {'MULTICA_TASK_ID': 7}}, {'active': 'true', 'env': {'MULTICA_TASK_ID': self.task_id}},
                    [], 'not json')
        with tempfile.TemporaryDirectory() as directory:
            for payload in payloads:
                with self.subTest(payload=payload):
                    environ = {'MULTICA_TASK_ENV_FILE': self.overlay(directory, payload)}
                    reply.adopt_task_env_file(environ)
                    self.assertNotIn('MULTICA_TASK_ID', environ)
            environ = {'MULTICA_TASK_ENV_FILE': str(Path(directory) / 'absent.json')}
            reply.adopt_task_env_file(environ)
            self.assertNotIn('MULTICA_TASK_ID', environ)
        environ = {}
        reply.adopt_task_env_file(environ)
        self.assertEqual(environ, {})

    def test_current_run_resolves_from_overlay_when_environment_has_no_task_id(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'config.json'
            config.write_text(json.dumps(CONFIG))
            text = Path(directory) / 'body.md'
            text.write_text('body')
            overlay = self.overlay(directory, {'active': True, 'env': {'MULTICA_TASK_ID': self.task_id}})
            environ = {key: value for key, value in os.environ.items() if key != 'MULTICA_TASK_ID'}
            environ['MULTICA_TASK_ENV_FILE'] = overlay
            with patch.dict(os.environ, environ, clear=True), \
                    patch.object(reply, 'resolve_current_run', side_effect=ValueError('stop_after_resolve')) as resolve:
                with self.assertRaisesRegex(ValueError, 'stop_after_resolve'):
                    reply.main(['--config', str(config), '--issue-id', 'I1', '--current-run', '--text-file', str(text)])
        self.assertEqual(resolve.call_args.args[3], self.task_id)


if __name__ == '__main__':
    unittest.main()
