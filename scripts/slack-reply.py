#!/usr/bin/env python3
"""Send a Relay reply with a code-generated attribution footer."""
import argparse
import fcntl
import hashlib
import json
import math
import os
import shutil
import re
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.parse
from urllib.error import HTTPError
from pathlib import Path


def envelope_from_text(text):
    body = text.split('\n', 1)[1]
    lines = body.replace('\r\n', '\n').split('\n')
    start, end = '<!-- relay-payload:v1 -->', '<!-- /relay-payload -->'
    if start in lines or end in lines:
        if lines.count(start) != 1 or lines.count(end) != 1:
            raise ValueError('invalid_payload_block')
        block = '\n'.join(lines[lines.index(start) + 1:lines.index(end)]).strip()
        match = re.fullmatch(r'(`{3,})json\n([\s\S]*)\n\1', block)
        if not match:
            raise ValueError('invalid_payload_block')
        body = match[2]
    data = json.loads(body)
    if not isinstance(data, dict) or not isinstance(data.get('eventPayload'), dict):
        raise ValueError('invalid_payload')
    return data


FOOTER_STATS = ('time', 'model', 'tools', 'skills')
DEFAULT_FOOTER_STATS = ('time',)
PR_STATE_SUFFIX = {
    'open': '',
    'approved': '✓',
    'commented': '💬',
    'changes_requested': '💬',
    'merged': '⤴',
    'closed': ' (closed)',
    'draft': ' (draft)',
}
MAX_ACTION_NOTE_LEN = 36
MAX_BRANCH_LEN = 24
MAX_GITHUB_ITEMS = 8


def validate_display_name(config):
    name = config.get('displayName')
    if not isinstance(name, str) or not name.strip() or not 1 <= len(name) <= 64 or re.search(r'[\n\r<>]', name):
        raise ValueError('invalid_display_name')
    return name


def compact_short_chat(config):
    if 'compactShortChat' not in config:
        return True
    value = config['compactShortChat']
    if not isinstance(value, bool):
        raise ValueError('invalid_compact_short_chat')
    return value


def model_alias(config, model):
    aliases = config.get('modelAliases')
    if aliases is None:
        return model
    if not isinstance(aliases, dict):
        raise ValueError('invalid_model_aliases')
    for key, val in aliases.items():
        if (not isinstance(key, str) or not key.strip() or not 1 <= len(key) <= 200
                or not isinstance(val, str) or not val.strip() or not 1 <= len(val) <= 40
                or re.search(r'[\r\n<>`|]', val)):
            raise ValueError('invalid_model_aliases')
    return aliases.get(model, model)


def should_show_model(config, channel_id):
    channels = config.get('showModelChannels')
    if channels is None:
        return False
    if not isinstance(channels, (list, tuple)):
        raise ValueError('invalid_show_model_channels')
    for item in channels:
        if not isinstance(item, str) or (item != 'all' and not re.fullmatch(r'[CDG][A-Z0-9]+', item)):
            raise ValueError('invalid_show_model_channels')
    return 'all' in channels or (isinstance(channel_id, str) and channel_id in channels)


def normalize_action_note(raw):
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValueError('invalid_action_note')
    # Reject control breaks, Slack mrkdwn/mention syntax and URLs so agent notes stay plain text.
    if re.search(r'[\r\n\v\f\u2028\u2029<>`|]', raw) or re.search(r'https?://', raw, re.IGNORECASE):
        raise ValueError('invalid_action_note')
    cleaned = re.sub(r'[ \t]+', ' ', raw).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_ACTION_NOTE_LEN:
        cleaned = cleaned[:MAX_ACTION_NOTE_LEN - 1].rstrip() + '…'
    return cleaned.replace('&', '&amp;')


def snapshot_model_info(config, envelope):
    snapshot = envelope.get('replyContext')
    if not isinstance(snapshot, dict):
        return None, False
    if (snapshot.get('type') != 'slack_reply_context' or snapshot.get('source') != 'agent_config'
            or snapshot.get('status') != 'available' or reply_assignee(config) != ('agent', snapshot.get('agentId'))):
        return None, False
    model = snapshot.get('model')
    if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}', model):
        return None, False
    return model, snapshot.get('serviceTier') == 'priority'


def default_note(config, seed):
    if 'defaultNotes' not in config or config['defaultNotes'] is None:
        return None
    value = config['defaultNotes']
    if isinstance(value, list) and value:
        # The run id picks the entry so every render of one run shows the same text.
        value = value[int(hashlib.sha256(str(seed).encode()).hexdigest(), 16) % len(value)]
    if not isinstance(value, str) or not value.strip() or not 1 <= len(value) <= 80 or re.search(r'[\r\n<>`|]', value):
        raise ValueError('invalid_default_notes')
    return value


def format_duration(seconds):
    if not isinstance(seconds, int) or isinstance(seconds, bool) or not 0 <= seconds <= 604800:
        return None
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f'{hours}h {minutes:02d}m'
    if minutes:
        return f'{minutes}m {seconds:02d}s'
    return f'{seconds}s'


def icon(config, name):
    defaults = {'time': '⏱️', 'model': '🤖', 'tools': '🔧', 'skills': '🪄', 'github': '🔗', 'multica': '↗️'}
    value = config.get('icons', {}).get(name, defaults[name])
    if not isinstance(value, str) or not 1 <= len(value) <= 80 or re.search(r'[\r\n<>`|]', value):
        raise ValueError('invalid_footer_icon')
    return value


def footer_stats(config):
    value = config.get('footerStats', DEFAULT_FOOTER_STATS)
    if not isinstance(value, (list, tuple)) or any(item not in FOOTER_STATS for item in value):
        raise ValueError('invalid_footer_stats')
    return set(value)


def parse_run_context(path, issue_id, task_id=None):
    if not path:
        return None
    data = json.loads(Path(path).read_text())
    version = data.get('version') if isinstance(data, dict) else None
    if (not isinstance(data, dict) or isinstance(version, bool) or version != 1 or data.get('issue_id') != issue_id
            or (task_id is not None and data.get('run_id') != task_id)):
        raise ValueError('invalid_run_context')
    stats = data.get('statistics')
    if not isinstance(stats, dict):
        raise ValueError('invalid_run_context')
    raw_duration = stats.get('duration_seconds')
    duration = format_duration(raw_duration)
    duration_seconds = raw_duration if duration is not None else None
    raw_model = stats.get('model')
    model = (raw_model if stats.get('model_source') == 'agent_config' and isinstance(raw_model, str)
             and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}', raw_model) else None)
    is_priority = bool(stats.get('service_tier_source') == 'agent_config' and stats.get('service_tier') == 'priority')
    counts = {}
    for key in ('tools', 'skills'):
        val = stats.get(key)
        counts[key] = val if isinstance(val, int) and not isinstance(val, bool) and 1 <= val <= 10000 else 0
    identifier, url = data.get('issue_identifier'), data.get('issue_url')
    valid_issue = None
    if isinstance(identifier, str) and re.fullmatch(r'[A-Z][A-Z0-9]{0,31}-[1-9][0-9]{0,15}', identifier) and isinstance(url, str):
        target = urllib.parse.urlsplit(url)
        if (target.scheme == 'https' and target.hostname and not target.username and not target.password
                and not target.query and not target.fragment and not re.search(r'[\s<>|\\]', url)
                and re.fullmatch(r'/[a-z0-9]+(?:-[a-z0-9]+)*/issues/' + re.escape(issue_id), target.path)):
            valid_issue = (identifier, url)
    return {
        'run_id': data.get('run_id'),
        'duration_seconds': duration_seconds,
        'duration': duration,
        'model': model,
        'is_priority': is_priority,
        'tools': counts['tools'],
        'skills': counts['skills'],
        'issue_identifier': valid_issue[0] if valid_issue else None,
        'issue_url': valid_issue[1] if valid_issue else None,
    }


def render_footer(config, envelope, run_context=None, action_note=None, has_github=False):
    name = validate_display_name(config)
    shown = footer_stats(config)
    channel_id = (envelope.get('eventPayload') or {}).get('channelId')
    ctx = run_context if isinstance(run_context, dict) else None
    is_short_chat = (
        compact_short_chat(config)
        and not has_github
        and ctx is not None
        and ctx['tools'] == 0
        and not ('skills' in shown and ctx['skills'] > 0)
        and ctx['duration_seconds'] is not None
        and ctx['duration_seconds'] < 25
    )
    if ctx and ctx['model']:
        model, is_priority = ctx['model'], ctx['is_priority']
    else:
        model, is_priority = snapshot_model_info(config, envelope)
    seed = (ctx['run_id'] if ctx and ctx.get('run_id') else None) \
        or (envelope.get('eventPayload') or {}).get('messageTs') \
        or (envelope.get('replyContext') or {}).get('agentId') or model or 'default'

    parts = [name]
    if ctx and ctx['duration'] and 'time' in shown and not is_short_chat:
        parts.append(ctx['duration'])
    show_model = ('model' in shown or should_show_model(config, channel_id)) and bool(model)
    if show_model:
        parts.append(model_alias(config, model) + (' ⚡ Fast' if is_priority else ''))
    note_text = action_note if action_note is not None else default_note(config, seed)
    if note_text:
        parts.append(note_text)
    if ctx:
        for key in ('tools', 'skills'):
            if key in shown and ctx[key] > 0:
                parts.append(f'{ctx[key]} {key}')
        if ctx['issue_identifier'] and ctx['issue_url']:
            if is_short_chat:
                parts.append(f'<{ctx["issue_url"]}|{icon(config, "multica")}>')
            else:
                parts.append(f'<{ctx["issue_url"]}|{ctx["issue_identifier"]}>')
    return ' · '.join(parts)


def truncate_branch(branch, max_len=MAX_BRANCH_LEN):
    return branch if len(branch) <= max_len else branch[:max_len - 1] + '…'


def github_footers(path, config=None):
    if not path:
        return []
    data = json.loads(Path(path).read_text())
    version = data.get('version') if isinstance(data, dict) else None
    if (not isinstance(data, dict) or isinstance(version, bool) or version != 1
            or not isinstance(data.get('pullRequests'), list)):
        raise ValueError('invalid_github_context')
    raw_branches = data.get('branches')
    branches = [] if raw_branches is None else raw_branches
    if not isinstance(branches, list) or len(data['pullRequests']) + len(branches) > 20:
        raise ValueError('invalid_github_context')
    cfg = config or {}
    parsed_prs, seen = [], set()
    for item in data['pullRequests']:
        if not isinstance(item, dict):
            raise ValueError('invalid_github_context')
        repository, branch, number, url = (item.get(key) for key in ('repository', 'branch', 'number', 'url'))
        raw_state = item.get('state')
        if raw_state is None:
            pr_state = 'open'
        elif isinstance(raw_state, str) and raw_state.strip().lower() in PR_STATE_SUFFIX:
            pr_state = raw_state.strip().lower()
        else:
            raise ValueError('invalid_github_context')
        branch_valid = (branch is None or (isinstance(branch, str) and bool(branch.strip())
                                           and 1 <= len(branch) <= 200 and not re.search(r'[\r\n`<>]', branch)))
        repo_valid = (isinstance(repository, str) and len(repository) <= 140
                      and bool(re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository))
                      and not any(seg in ('.', '..') for seg in repository.split('/', 1)))
        if (not repo_valid or not branch_valid
                or not isinstance(number, int) or isinstance(number, bool) or number < 1
                or url != f'https://github.com/{repository}/pull/{number}'):
            raise ValueError('invalid_github_context')
        if url in seen:
            continue
        seen.add(url)
        parsed_prs.append({'repository': repository, 'repo': repository.split('/', 1)[1],
                           'branch': branch, 'number': number, 'url': url, 'state': pr_state})
    parsed_branches, branch_keys = [], set()
    for item in branches:
        if not isinstance(item, dict):
            raise ValueError('invalid_github_context')
        repository, branch = item.get('repository'), item.get('branch')
        repo_valid = (isinstance(repository, str) and len(repository) <= 140
                      and bool(re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository))
                      and not any(seg in ('.', '..') for seg in repository.split('/', 1)))
        if (not repo_valid
                or not isinstance(branch, str) or not branch.strip() or not 1 <= len(branch) <= 200
                or re.search(r'[\r\n`<>]', branch)):
            raise ValueError('invalid_github_context')
        key = (repository, branch)
        if key in branch_keys or any(x['repository'] == repository and x.get('branch') == branch for x in parsed_prs):
            continue
        branch_keys.add(key)
        parsed_branches.append({'repo': repository.split('/', 1)[1], 'branch': branch})
    if len(parsed_prs) + len(parsed_branches) > MAX_GITHUB_ITEMS:
        raise ValueError('invalid_github_context')

    groups = {}
    for pr in parsed_prs:
        groups.setdefault(pr['repository'], []).append(pr)
    chunks = []
    for items in groups.values():
        nums = ' '.join(f'<{pr["url"]}|#{pr["number"]}>{PR_STATE_SUFFIX[pr["state"]]}' for pr in items)
        chunks.append(f'{items[0]["repo"]} {nums}')
    for br in parsed_branches:
        safe_branch = truncate_branch(br['branch']).replace('&', '&amp;')
        chunks.append(f'{br["repo"]} `{safe_branch}`')
    return [f'{icon(cfg, "github")} ' + ' · '.join(chunks)] if chunks else []


MARKDOWN_BLOCK_LIMIT = 12000
_FENCE_OPEN_RE = re.compile(r'(?m)^[ \t]{0,3}(?P<marker>`{3,}|~{3,})[^\n]*(?:\n|$)')
_URL_START_RE = re.compile(r'(?:https?://|mailto:)', re.I)


def _protected_markdown_segments(text):
    result = []
    pos = 0
    while pos < len(text):
        match = _FENCE_OPEN_RE.search(text, pos)
        if match is None:
            result.extend(_inline_markdown_segments(text[pos:]))
            break
        result.extend(_inline_markdown_segments(text[pos:match.start()]))
        marker = match.group('marker')
        close = re.compile(
            rf'(?m)^[ \t]{{0,3}}{re.escape(marker[0])}{{{len(marker)},}}[ \t]*(?:\n|$)'
        ).search(text, match.end())
        if close is None:
            result.append((True, text[match.start():]))
            break
        result.append((True, text[match.start():close.end()]))
        pos = close.end()
    return result or [(False, text)]


def _inline_markdown_segments(text):
    result = []
    pos = 0
    while pos < len(text):
        start = text.find('`', pos)
        if start < 0:
            if pos < len(text):
                result.extend(_link_destination_segments(text[pos:]))
            break
        if start > pos:
            result.extend(_link_destination_segments(text[pos:start]))
        end_run = start
        while end_run < len(text) and text[end_run] == '`':
            end_run += 1
        marker = text[start:end_run]
        close = text.find(marker, end_run)
        if close < 0:
            result.append((True, text[start:]))
            break
        close += len(marker)
        result.append((True, text[start:close]))
        pos = close
    return result


def _link_destination_segments(text):
    result = []
    pos = 0
    while pos < len(text):
        opener = text.find('](', pos)
        url_match = _URL_START_RE.search(text, pos)
        url_start = url_match.start() if url_match else -1
        if opener < 0 and url_start < 0:
            break
        if url_start >= 0 and (opener < 0 or url_start < opener):
            cursor = url_start
            depth = 0
            while cursor < len(text):
                ch = text[cursor]
                if ch.isspace() or ch in '<>"\'，。；：！？、（）《》【】「」『』〔〕〈〉“”‘’':
                    break
                if ch == '\\' and cursor + 1 < len(text):
                    cursor += 2
                    continue
                if ch == '(':
                    depth += 1
                elif ch == ')':
                    if depth == 0:
                        break
                    depth -= 1
                cursor += 1
            if url_start > pos:
                result.append((False, text[pos:url_start]))
            result.append((True, text[url_start:cursor]))
            pos = cursor
            continue
        dest_start = opener + 2
        depth = 1
        cursor = dest_start
        close = -1
        while cursor < len(text):
            ch = text[cursor]
            if ch == '\\':
                cursor += 2
                continue
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0:
                    close = cursor
                    break
            cursor += 1
        if close < 0:
            break
        if dest_start > pos:
            result.append((False, text[pos:dest_start]))
        result.append((True, text[dest_start:close]))
        pos = close
    if pos < len(text):
        result.append((False, text[pos:]))
    return result or ([(False, text)] if text else [])


def _is_escaped_at(text, index):
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and text[cursor] == '\\':
        backslashes += 1
        cursor -= 1
    return (backslashes % 2) == 1


def _is_slack_punct(ch):
    # Slack's server-side Markdown parser (`markdown` block and `markdown_text`)
    # classifies only ASCII punctuation/symbols as punctuation; non-ASCII characters
    # (including CJK ideographs and full-width CJK punctuation like `：`/`（`/`）`/`“`/`”`)
    # are treated as non-punctuation word characters.
    return bool(ch) and ord(ch) < 128 and not ch.isalnum() and not ch.isspace()


def _needs_bold_boundary_space(outer_ch, inner_ch):
    if not outer_ch or outer_ch.isspace() or _is_slack_punct(outer_ch):
        return False
    return _is_slack_punct(inner_ch)


_NON_OPENING_FOLLOWERS = frozenset('，。；：！？、)]}）〉》」』】〕')
_LEADING_GLOB_PREDECESSORS = frozenset("([{'\"，。；：！？、：《【「『（")
_TRAILING_GLOB_FOLLOWERS = frozenset(",.;:!?，。；：！？、)]}）〉》」』】〕\"'")


def _is_trailing_path_glob(text, index):
    n = len(text)
    if index > 0 and text[index - 1] == '/':
        prev_ok = index == 1 or (
            ord(text[index - 2]) < 128
            and (text[index - 2].isalnum() or text[index - 2] in '._-~*')
        )
        next_ok = index + 2 >= n or text[index + 2].isspace() or text[index + 2] in _TRAILING_GLOB_FOLLOWERS
        return prev_ok and next_ok
    return False


def _is_unopened_path_glob(text, index, protected_mask):
    n = len(text)
    if index + 2 < n and text[index + 2] == '/':
        prev_ok = (index == 0 or text[index - 1].isspace()
                   or ord(text[index - 1]) >= 128
                   or text[index - 1] in _LEADING_GLOB_PREDECESSORS)
        if not prev_ok:
            return False
        if index + 3 < n and text[index + 3] == '*':
            return True
        sim_open = True
        stray = 0
        k = index + 3
        while k + 1 < n and text[k] != '\n':
            if (text[k] == '*' and text[k + 1] == '*'
                    and not protected_mask[k] and not protected_mask[k + 1]
                    and text[k - 1] != '*'
                    and (k + 2 >= n or text[k + 2] != '*')
                    and not _is_escaped_at(text, k)):
                if text[k - 1] == '/' and k + 2 < n and text[k + 2] == '/':
                    k += 2
                    continue
                if sim_open and not text[k - 1].isspace():
                    sim_open = False
                    k += 2
                    continue
                if not sim_open and _is_trailing_path_glob(text, k):
                    k += 2
                    continue
                nxt = text[k + 2] if k + 2 < n and text[k + 2] != '\n' else ''
                can_open_k = (bool(nxt) and not nxt.isspace()
                              and nxt not in _NON_OPENING_FOLLOWERS
                              and not (nxt in ',.;:!?' and (k + 3 >= n or text[k + 3].isspace())))
                if not sim_open and can_open_k:
                    sim_open = True
                else:
                    stray += 1
                k += 2
                continue
            k += 1
        return sim_open or stray > 0
    return _is_trailing_path_glob(text, index)


def normalize_markdown_bold(text):
    if '**' not in text:
        return text
    segments = _protected_markdown_segments(text)
    full = ''.join(seg for _, seg in segments)
    protected_mask = bytearray(len(full))
    offset = 0
    for protected, seg in segments:
        end = offset + len(seg)
        if protected:
            protected_mask[offset:end] = b'\x01' * len(seg)
        offset = end

    space_insertions = set()
    glob_escapes = set()
    open_pos = None
    i = 0
    n = len(full)
    while i < n:
        ch = full[i]
        if ch == '\n':
            open_pos = None
            i += 1
            continue
        if (i + 1 < n and ch == '*' and full[i + 1] == '*'
                and not protected_mask[i] and not protected_mask[i + 1]
                and (i == 0 or full[i - 1] != '*')
                and (i + 2 >= n or full[i + 2] != '*')
                and not _is_escaped_at(full, i)):
            if i > 0 and full[i - 1] == '/' and i + 2 < n and full[i + 2] == '/':
                glob_escapes.add(i)
                i += 2
                continue
            can_close = open_pos is not None and i > open_pos + 2 and not full[i - 1].isspace()
            if can_close:
                inner_first = full[open_pos + 2]
                inner_last = full[i - 1]
                if open_pos > 0 and full[open_pos - 1] != '\n':
                    if _needs_bold_boundary_space(full[open_pos - 1], inner_first):
                        space_insertions.add(open_pos)
                if i + 2 < n and full[i + 2] != '\n':
                    if _needs_bold_boundary_space(full[i + 2], inner_last):
                        space_insertions.add(i + 2)
                open_pos = None
                i += 2
                continue
            if open_pos is None and _is_unopened_path_glob(full, i, protected_mask):
                glob_escapes.add(i)
                i += 2
                continue
            next_ch = full[i + 2] if i + 2 < n else ''
            can_open = (bool(next_ch) and not next_ch.isspace()
                        and next_ch not in _NON_OPENING_FOLLOWERS
                        and not (next_ch in ',.;:!?' and (i + 3 >= n or full[i + 3].isspace())))
            if can_open:
                open_pos = i
            i += 2
            continue
        i += 1

    events = [(pos, ' ') for pos in space_insertions]
    for pos in glob_escapes:
        events.append((pos, '\\'))
        events.append((pos + 1, '\\'))
    if not events:
        return full
    events.sort(key=lambda item: item[0])
    pieces = []
    last = 0
    for pos, ins in events:
        pieces.append(full[last:pos])
        pieces.append(ins)
        last = pos
    pieces.append(full[last:])
    return ''.join(pieces)


def render_reply(config, envelope, text, delivery_block_id=None, github_rows=None,
                 run_context=None, action_note=None):
    event = envelope['eventPayload']
    if event.get('teamId') != config['teamId'] or not re.fullmatch(r'[CDG][A-Z0-9]+', event.get('channelId', '')):
        raise ValueError('invalid_reply_scope')
    if not re.fullmatch(r'\d+\.\d{1,6}', event.get('threadTs', '')):
        raise ValueError('invalid_thread')
    note = normalize_action_note(action_note)
    body = text.strip()
    display_name = validate_display_name(config)
    # Strip only an explicit attribution prefix, not a name in ordinary prose.
    body = re.sub(r'^\s*' + re.escape(display_name) + r'\s*[:：]\s*', '', body, count=1).strip()
    if not body or len(body) > 35000:
        raise ValueError('invalid_reply_length')
    markdown_body = normalize_markdown_bold(body)
    if len(markdown_body) <= MARKDOWN_BLOCK_LIMIT:
        body = markdown_body
        blocks = [{'type': 'markdown', 'text': body}]
    else:
        # Slack caps markdown blocks at 12,000 characters per message; longer bodies fall back to mrkdwn sections.
        blocks = [{'type': 'section', 'text': {'type': 'mrkdwn', 'text': body[i:i + 3000]}} for i in range(0, len(body), 3000)]
    footer = render_footer(config, envelope, run_context=run_context, action_note=note,
                           has_github=bool(github_rows))
    context_lines = [line for line in [*(github_rows or []), footer] if line]
    for line in context_lines[:-1]:
        blocks.append({'type': 'context', 'elements': [{'type': 'mrkdwn', 'text': line}]})
    context = {'type': 'context', 'elements': [{'type': 'mrkdwn', 'text': context_lines[-1]}]}
    if delivery_block_id:
        context['block_id'] = delivery_block_id
    blocks.append(context)
    return {'channel': event['channelId'], 'thread_ts': event['threadTs'], 'text': body + '\n\n' + '\n'.join(context_lines),
            'blocks': blocks, 'unfurl_links': False, 'unfurl_media': False}


def reply_assignee(config):
    kind = config.get('assigneeType', 'agent')
    target = config.get('assigneeId') or (config.get('agentId') if kind == 'agent' else None)
    if kind not in ('agent', 'squad') or not isinstance(target, str) or not target.strip():
        raise ValueError('invalid_assignee_config')
    legacy = config.get('legacyAgentId')
    if legacy and (kind != 'squad' or config.get('threadScopeId') != legacy):
        raise ValueError('invalid_migration_scope')
    legacy_squad = config.get('legacySquadId')
    if legacy_squad and (kind != 'agent' or (config.get('threadScopeId') or target) != target):
        raise ValueError('invalid_migration_scope')
    return kind, target


UUID_PATTERN = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'


def flatten_comment_rows(rows):
    flat = []
    for item in rows:
        if isinstance(item, dict):
            flat.append(item)
            replies = item.get('replies')
            if isinstance(replies, list):
                flat.extend(flatten_comment_rows(replies))
    return flat


def read_source(config, issue_id, comment_id, runner=subprocess.run):
    return read_reply_source(config, issue_id, comment_id, runner)[0]


def read_reply_source(config, issue_id, comment_id, runner=subprocess.run):
    """Return (envelope, kind); kind is 'relay', 'owner_comment' or 'handoff'."""
    issue = multica_json(config, ['issue', 'get', issue_id], runner)
    kind, target = reply_assignee(config)
    assigned = (issue.get('assignee_type'), issue.get('assignee_id'))
    legacy = ((kind == 'squad' and config.get('legacyAgentId') and assigned == ('agent', config['legacyAgentId']))
              or (kind == 'agent' and config.get('legacySquadId') and assigned == ('squad', config['legacySquadId'])))
    if (issue.get('workspace_id') != config['workspaceId'] or issue.get('project_id') != config['projectId']
            or (assigned != (kind, target) and not legacy)):
        raise ValueError('invalid_issue_scope')
    source = issue.get('description', '')
    if comment_id:
        rows = multica_json(config, ['issue', 'comment', 'list', issue_id,
                                     '--thread', comment_id, '--tail', '0'], runner)
        if not isinstance(rows, list):
            raise ValueError('multica_read_failed')
        rows = flatten_comment_rows(rows)
        row = next((row for row in rows if row.get('id') == comment_id), None)
        if not row:
            # `--tail 0` returns only the thread root; a reply nested in a thread needs the full thread.
            rows = multica_json(config, ['issue', 'comment', 'list', issue_id,
                                         '--thread', comment_id, '--full'], runner)
            if not isinstance(rows, list):
                raise ValueError('multica_read_failed')
            rows = flatten_comment_rows(rows)
            row = next((row for row in rows if row.get('id') == comment_id), None)
        if not row:
            raise ValueError('source_comment_missing')
        content = row.get('content', '')
        if isinstance(content, str) and content.startswith('<!-- relay-message:'):
            return envelope_from_text(content), 'relay'
        fallback_match = re.match(r'^<!-- relay-steer-fallback:(' + UUID_PATTERN + r') -->\n', content) \
            if isinstance(content, str) else None
        if fallback_match and fallback_match.group(1) != comment_id:
            return read_reply_source(config, issue_id, fallback_match.group(1), runner)
        # The Relay may also post as the owner, so markers are checked first. An owner's own
        # Multica comment carries no Slack envelope; it replies to the Issue's original thread.
        owner = config.get('ownerMulticaUserId')
        if (isinstance(owner, str) and re.fullmatch(UUID_PATTERN, owner)
                and row.get('author_type') == 'member' and row.get('author_id') == owner
                and row.get('issue_id') == issue_id
                and isinstance(source, str) and source.startswith('<!-- relay-thread:')):
            return envelope_from_text(source), 'owner_comment'
        # A delegated agent hands its result back with its own comment. The reply still answers
        # the Slack request that started the comment thread, or the Issue's first request.
        if (row.get('author_type') == 'agent' and row.get('issue_id') == issue_id
                and (kind == 'squad' or row.get('author_id') != target)):
            root = next((r for r in rows if isinstance(r, dict) and not r.get('parent_id')), None)
            root_content = root.get('content', '') if root else ''
            if isinstance(root_content, str) and root_content.startswith('<!-- relay-message:'):
                return envelope_from_text(root_content), 'handoff'
            if isinstance(source, str) and source.startswith('<!-- relay-thread:'):
                return envelope_from_text(source), 'handoff'
        raise ValueError('invalid_relay_source')
    if not source.startswith('<!-- relay-thread:'):
        raise ValueError('invalid_relay_source')
    return envelope_from_text(source), 'relay'


def read_wakeup_source(config, issue_id, comment_id, task_id, runner=subprocess.run):
    if not isinstance(task_id, str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', task_id):
        raise ValueError('invalid_wakeup_run')
    runs = multica_json(config, ['issue', 'runs', issue_id], runner)
    if not isinstance(runs, list):
        raise ValueError('invalid_wakeup_run')
    run = next((item for item in runs if isinstance(item, dict) and item.get('id') == task_id), None)
    if (not run or run.get('issue_id') != issue_id or run.get('workspace_id') != config['workspaceId']
            or run.get('status') != 'running' or not isinstance(run.get('wakeup_id'), str)):
        raise ValueError('invalid_wakeup_run')
    kind, target = reply_assignee(config)
    if kind == 'agent' and run.get('agent_id') != target:
        raise ValueError('invalid_wakeup_run')
    wakeup = multica_json(config, ['issue', 'wakeup', 'get', issue_id, run['wakeup_id']], runner)
    if (not isinstance(wakeup, dict) or wakeup.get('id') != run['wakeup_id']
            or wakeup.get('workspace_id') != config['workspaceId'] or wakeup.get('issue_id') != issue_id
            or wakeup.get('agent_id') != run.get('agent_id')
            or wakeup.get('parent_comment_id') != run.get('trigger_comment_id')
            or wakeup.get('kind') not in ('cron', 'every', 'at')):
        raise ValueError('invalid_wakeup_source')
    source_comment_id = wakeup.get('parent_comment_id')
    if comment_id is not None and comment_id != source_comment_id:
        raise ValueError('wakeup_comment_mismatch')
    envelope, kind = read_reply_source(config, issue_id, source_comment_id, runner)
    if kind != 'relay':
        # A wakeup must descend from a Slack-authorized source; an Agent can schedule one off any comment.
        raise ValueError('invalid_wakeup_source')
    return envelope, source_comment_id, 'wakeup:' + wakeup['id'] + ':run:' + task_id


def adopt_task_env_file(environ=None):
    """Fill MULTICA_TASK_ID from the daemon's task env overlay when the process environment lacks it.

    A warm pooled runtime (persistent Claude Code, Codex app-server) outlives one task, so the daemon
    keeps per-task variables out of the process environment and writes them to the JSON file named
    by MULTICA_TASK_ENV_FILE: {"active": true, "env": {...}}. Only the task id is copied; the task
    token stays in the file, where the multica CLI reads it.
    """
    environ = os.environ if environ is None else environ
    if environ.get('MULTICA_TASK_ID'):
        return
    path = environ.get('MULTICA_TASK_ENV_FILE')
    if not path:
        return
    try:
        payload = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return
    env = payload.get('env') if isinstance(payload, dict) and payload.get('active') is True else None
    task_id = env.get('MULTICA_TASK_ID') if isinstance(env, dict) else None
    if isinstance(task_id, str) and task_id:
        environ['MULTICA_TASK_ID'] = task_id


TIME_WAKEUP_KINDS = ('cron', 'every', 'at')
RUN_CONTEXT_SCRIPT = Path(__file__).resolve().parents[1] / 'multica-skills/multica-final-reply/scripts/run_context.py'


def resolve_current_run(config, issue_id, comment_id, task_id, runner=subprocess.run, include_supplements=False):
    """Return (trigger comment id, is scheduled wakeup[, supplement comment ids]) for MULTICA_TASK_ID."""
    if not isinstance(task_id, str) or not re.fullmatch(UUID_PATTERN, task_id):
        raise ValueError('invalid_current_run')
    runs = multica_json(config, ['issue', 'runs', issue_id], runner)
    run = next((item for item in runs if isinstance(item, dict) and item.get('id') == task_id), None) \
        if isinstance(runs, list) else None
    if (not run or run.get('issue_id') != issue_id or run.get('workspace_id') != config['workspaceId']
            or run.get('status') != 'running'):
        raise ValueError('invalid_current_run')
    trigger = run.get('trigger_comment_id') or None
    if comment_id is not None and comment_id != trigger:
        raise ValueError('current_run_comment_mismatch')
    scheduled = False
    if isinstance(run.get('wakeup_id'), str):
        wakeup = multica_json(config, ['issue', 'wakeup', 'get', issue_id, run['wakeup_id']], runner)
        # Event wakeups answer their trigger comment like any follow-up; only time wakeups get a new occurrence.
        scheduled = isinstance(wakeup, dict) and wakeup.get('kind') in TIME_WAKEUP_KINDS
    if not include_supplements:
        return trigger, scheduled
    folded_raw = [*(run.get('coalesced_comment_ids') or []), *(run.get('supplement_comment_ids') or [])]
    supplements = list(dict.fromkeys(
        item for item in folded_raw
        if isinstance(item, str) and re.fullmatch(UUID_PATTERN, item) and item != trigger
    ))
    return trigger, scheduled, supplements


def collect_run_context(issue_id, runner=subprocess.run, script=RUN_CONTEXT_SCRIPT):
    """Best effort: statistics are omitted when collection fails, never block the reply."""
    if not script.is_file():
        print(json.dumps({'warning': 'run_context_script_missing'}), file=sys.stderr)
        return None
    directory = tempfile.mkdtemp(prefix='relay-run-context-')
    output = Path(directory) / 'run-context.json'
    try:
        # run_context.py may make three 30 s CLI reads.
        result = runner([sys.executable, str(script), '--issue', issue_id, '--output', str(output)],
                        capture_output=True, text=True, timeout=100)
        if result.returncode == 0 and output.is_file():
            return str(output)
    except (OSError, subprocess.SubprocessError):
        pass
    shutil.rmtree(directory, ignore_errors=True)
    return None


# The Multica CLI intermittently fails with "Could not reach the Multica server".
MULTICA_READ_RETRY_DELAYS = (2, 5)


def multica_json(config, args, runner=subprocess.run, timeout=15, sleep=time.sleep):
    """Run a read-only Multica CLI command, retrying transient failures; writes never go through here."""
    command = ['multica', '--server-url', config['serverUrl'],
               '--workspace-id', config['workspaceId'], *args, '--output', 'json']
    for delay in (*MULTICA_READ_RETRY_DELAYS, None):
        try:
            result = runner(command, capture_output=True, text=True, timeout=timeout)
            if not result.returncode:
                return json.loads(result.stdout)
        except (json.JSONDecodeError, TypeError, OSError, subprocess.SubprocessError):
            pass
        if delay is None:
            raise ValueError('multica_read_failed')
        sleep(delay)


def task_attachments(config, issue_id, task_id, runner=subprocess.run):
    if not isinstance(task_id, str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', task_id):
        raise ValueError('invalid_attachment_task')
    rows = multica_json(config, ['issue', 'comment', 'list', issue_id,
                                 '--full', '--summary'], runner)
    if not isinstance(rows, list):
        raise ValueError('invalid_task_attachments')
    attachments, seen, total = [], set(), 0
    for row in rows:
        if not isinstance(row, dict) or row.get('source_task_id') != task_id:
            continue
        items = row.get('attachments', [])
        if not isinstance(items, list):
            raise ValueError('invalid_task_attachments')
        for item in items:
            if not isinstance(item, dict):
                raise ValueError('invalid_task_attachments')
            attachment_id, filename, size = item.get('id'), item.get('filename'), item.get('size_bytes')
            if (not isinstance(attachment_id, str)
                    or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', attachment_id)
                    or not isinstance(filename, str) or not 1 <= len(filename) <= 255
                    or filename in ('.', '..') or Path(filename).name != filename
                    or re.search(r'[\\\x00-\x1f\x7f]', filename)
                    or not isinstance(size, int) or isinstance(size, bool) or not 1 <= size <= 25 * 1024 * 1024):
                raise ValueError('invalid_task_attachments')
            if attachment_id in seen:
                continue
            seen.add(attachment_id)
            total += size
            attachments.append({'id': attachment_id, 'filename': filename, 'size_bytes': size})
    if not attachments:
        raise ValueError('task_attachments_missing')
    if len(attachments) > 20 or total > 100 * 1024 * 1024:
        raise ValueError('task_attachments_too_large')
    return attachments


def delivery_identity(config, issue_id, comment_id, occurrence=None):
    kind, target = reply_assignee(config)
    scope = config.get('threadScopeId') or (target if kind == 'agent' else 'squad:' + target)
    fields = [config['workspaceId'], config['projectId'], scope, issue_id, comment_id or '']
    if occurrence is not None:
        fields.append(occurrence)
    return hashlib.sha256('\0'.join(fields).encode()).hexdigest()


class SlackRateLimited(ValueError):
    def __init__(self, retry_after):
        super().__init__('slack_rate_limited')
        self.retry_after = retry_after


class StaleThreadError(ValueError):
    def __init__(self, reason, latest_ts, new_messages):
        super().__init__('thread_changed_since_trigger')
        self.reason = reason
        self.latest_ts = latest_ts
        self.new_messages = new_messages


def retry_after_seconds(headers):
    value = (headers or {}).get('Retry-After', '').strip()
    # Slack specifies seconds; a missing/malformed header gets a conservative
    # cooldown instead of an immediate retry loop.
    return int(value) if re.fullmatch(r'[0-9]+', value) else 60


def slack_call(token, method, payload=None, query=None, opener=urllib.request.urlopen, timeout=20):
    url = 'https://slack.com/api/' + method
    if query:
        url += '?' + urllib.parse.urlencode(query)
    request = urllib.request.Request(url, data=None if payload is None else json.dumps(payload).encode(),
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json; charset=utf-8'},
        method='GET' if payload is None else 'POST')
    try:
        with opener(request, timeout=timeout) as response:
            headers = getattr(response, 'headers', {})
            data = json.load(response)
    except HTTPError as error:
        try:
            if error.code == 429:
                raise SlackRateLimited(retry_after_seconds(error.headers)) from None
            raise ValueError('slack_lookup_failed' if payload is None else 'slack_delivery_unknown') from None
        finally:
            error.close()
    if not isinstance(data, dict) or data.get('ok') is not True:
        code = data.get('error') if isinstance(data, dict) else None
        if isinstance(data, dict) and data.get('ok') is False and code in ('rate_limited', 'ratelimited'):
            raise SlackRateLimited(retry_after_seconds(headers))
        if payload is None:
            if isinstance(data, dict) and data.get('ok') is False and code == 'message_not_found' and method == 'reactions.get':
                raise ValueError('slack_message_not_found')
            raise ValueError('slack_lookup_failed')
        # Only documented admission/validation failures prove the message was
        # not sent. Server failures and unknown responses retain the intent.
        rejected = {
            'access_denied', 'accesslimited', 'account_inactive', 'app_access_restricted',
            'as_user_not_supported', 'attachment_payload_limit_exceeded', 'cannot_reply_to_message',
            'channel_not_found', 'ekm_access_denied', 'enterprise_is_restricted',
            'invalid_arg_name', 'invalid_arguments', 'invalid_array_arg', 'invalid_auth',
            'invalid_blocks', 'invalid_blocks_format', 'invalid_charset', 'invalid_form_data',
            'invalid_metadata_format', 'invalid_metadata_schema', 'invalid_post_type',
            'is_archived', 'markdown_text_conflict', 'metadata_must_be_sent_from_app',
            'metadata_too_large', 'missing_post_type', 'missing_scope', 'msg_blocks_too_long',
            'no_permission', 'no_text', 'not_allowed_token_type', 'not_authed', 'not_in_channel',
            'restricted_action', 'restricted_action_non_threadable_channel',
            'restricted_action_read_only_channel', 'restricted_action_thread_locked',
            'restricted_action_thread_only_channel', 'send_on_behalf_not_allowed',
            'team_access_not_granted', 'token_expired', 'token_revoked', 'too_many_attachments',
        }
        if isinstance(data, dict) and data.get('ok') is False and isinstance(code, str) and code in rejected:
            raise ValueError('slack_send_rejected')
        raise ValueError('slack_delivery_unknown')
    return data


def update_session_status(config, envelope, issue_id, status, runner=subprocess.run, opener=urllib.request.urlopen):
    setting = config.get('sessionStatus')
    if setting is None:
        return 'disabled'
    try:
        if (not isinstance(setting, dict) or setting.get('tokenEnv') != 'SLACK_BOT_TOKEN'
                or not isinstance(setting.get('userId'), str)):
            return 'invalid_config'
        token = os.environ.get(setting['tokenEnv'])
        if not token:
            return 'unavailable'
        if status != 'processing':
            runs = multica_json(config, ['issue', 'runs', issue_id], runner)
            current = os.environ.get('MULTICA_TASK_ID')
            if (not isinstance(runs, list) or not current
                    or not any(isinstance(r, dict) and r.get('id') == current for r in runs)):
                return 'unavailable'
            if any(r.get('id') != current and r.get('status') in
                   ('running', 'queued', 'dispatched', 'waiting_local_directory') for r in runs):
                return 'other_run_active'
        identity = slack_call(token, 'auth.test', opener=opener)
        if identity.get('user_id') != setting['userId'] or identity.get('team_id') != config['teamId']:
            return 'actor_mismatch'
        event = envelope['eventPayload']
        if event.get('teamId') != config['teamId']:
            return 'source_mismatch'
        slack_call(token, 'agents.sessions.setStatus', payload={
            'channel_id': event['channelId'], 'thread_ts': event['threadTs'], 'status': status}, opener=opener)
        return status
    except Exception:
        return 'unavailable'


def clear_start_reaction(config, envelope, dry_run=False, opener=urllib.request.urlopen):
    return clear_configured_reaction(config, envelope, 'startReaction', dry_run, opener)


def clear_queued_reaction(config, envelope, opener=urllib.request.urlopen):
    """Best effort: the queued marker is presentation only and must never fail a delivered reply."""
    if config.get('queuedReaction') is None:
        return 'disabled'
    try:
        return clear_configured_reaction(config, envelope, 'queuedReaction', False, opener)['action']
    except Exception:
        return 'unavailable'


def clear_offline_reaction(config, envelope, opener=urllib.request.urlopen):
    """Best effort: clear the offline-runtime marker once the local runtime wakes and finishes."""
    if config.get('offlineReaction') is None:
        return 'disabled'
    try:
        return clear_configured_reaction(config, envelope, 'offlineReaction', False, opener)['action']
    except Exception:
        return 'unavailable'


def clear_supplement_reactions(config, issue_id, supplement_ids, clear_start=False,
                               runner=subprocess.run, opener=urllib.request.urlopen):
    """Best effort: clean up queued/pending/offline (and on silent runs, start) reactions on folded follow-ups."""
    if not supplement_ids:
        return []
    cleaned = []
    for sup_id in supplement_ids:
        try:
            sup_envelope, sup_kind = read_reply_source(config, issue_id, sup_id, runner)
            if sup_kind != 'relay':
                continue
            entry = {'comment_id': sup_id, 'queued_reaction': clear_queued_reaction(config, sup_envelope, opener)}
            if config.get('offlineReaction') is not None:
                entry['offline_reaction'] = clear_offline_reaction(config, sup_envelope, opener)
            if config.get('steerPendingReaction') is not None:
                try:
                    entry['steer_pending_reaction'] = clear_configured_reaction(
                        config, sup_envelope, 'steerPendingReaction', False, opener)['action']
                except Exception:
                    entry['steer_pending_reaction'] = 'unavailable'
            if clear_start and config.get('startReaction') is not None:
                try:
                    entry['start_reaction'] = clear_start_reaction(config, sup_envelope, False, opener)['action']
                except Exception:
                    entry['start_reaction'] = 'unavailable'
            cleaned.append(entry)
        except Exception:
            cleaned.append({'comment_id': sup_id, 'status': 'unavailable'})
    return cleaned


def clear_configured_reaction(config, envelope, key, dry_run=False, opener=urllib.request.urlopen):
    setting = config.get(key)
    if (not isinstance(setting, dict)
            or not isinstance(setting.get('name'), str)
            or not re.fullmatch(r'[a-z0-9_+\-]+', setting['name'])
            or not isinstance(setting.get('userId'), str)
            or not re.fullmatch(r'[UW][A-Z0-9]+', setting['userId'])
            or setting.get('tokenEnv') not in ('SLACK_USER_TOKEN', 'SLACK_BOT_TOKEN')):
        raise ValueError('invalid_start_reaction_config')
    event = envelope['eventPayload']
    channel, timestamp = event.get('channelId'), event.get('messageTs')
    if (not isinstance(channel, str) or not re.fullmatch(r'[CGD][A-Z0-9]+', channel)
            or not isinstance(timestamp, str) or not re.fullmatch(r'\d+\.\d{1,6}', timestamp)
            or event.get('teamId') != config.get('teamId')):
        raise ValueError('invalid_reaction_source')
    token = os.environ.get(setting['tokenEnv'])
    if not token:
        raise ValueError('reaction_token_missing')
    actor = slack_call(token, 'auth.test', opener=opener)
    if actor.get('user_id') != setting['userId'] or actor.get('team_id') != config['teamId']:
        raise ValueError('reaction_actor_mismatch')

    def present():
        try:
            result = slack_call(token, 'reactions.get', query={
                'channel': channel, 'timestamp': timestamp, 'full': 'true'}, opener=opener)
        except ValueError as err:
            if str(err) == 'slack_message_not_found':
                return None
            raise
        message = result.get('message')
        if (not isinstance(message, dict) or message.get('ts') != timestamp
                or result.get('channel') != channel):
            raise ValueError('reaction_message_mismatch')
        reactions = message.get('reactions', [])
        if not isinstance(reactions, list):
            raise ValueError('invalid_reaction_response')
        found = False
        for reaction in reactions:
            if (not isinstance(reaction, dict) or not isinstance(reaction.get('name'), str)
                    or not isinstance(reaction.get('users'), list)
                    or any(not isinstance(user, str) for user in reaction['users'])):
                raise ValueError('invalid_reaction_response')
            if reaction['name'] == setting['name'] and setting['userId'] in reaction['users']:
                found = True
        return found

    exists = present()
    if exists is None:
        return {'ok': True, 'action': 'already_absent', 'reason': 'message_not_found'}
    if dry_run:
        return {'ok': True, 'action': 'would_remove' if exists else 'already_absent',
                'channel': channel, 'ts': timestamp, 'reaction': setting['name'], 'user_id': setting['userId']}
    if not exists:
        return {'ok': True, 'action': 'already_absent'}
    try:
        slack_call(token, 'reactions.remove', payload={
            'channel': channel, 'timestamp': timestamp, 'name': setting['name']}, opener=opener)
    except Exception:
        # A timeout or no_reaction can follow a successful removal; read back before deciding.
        if not present():
            return {'ok': True, 'action': 'removed'}
        raise ValueError('reaction_cleanup_unverified') from None
    if present():
        raise ValueError('reaction_cleanup_unverified')
    return {'ok': True, 'action': 'removed'}


def verify_reply_root(token, envelope, opener=urllib.request.urlopen):
    event = envelope['eventPayload']
    data = slack_call(token, 'conversations.replies', query={
        'channel': event['channelId'], 'ts': event['threadTs'], 'inclusive': 'true', 'limit': '1'
    }, opener=opener)
    messages = data.get('messages')
    if not isinstance(messages, list):
        raise ValueError('slack_lookup_failed')
    if not any(isinstance(message, dict) and message.get('ts') == event['threadTs'] for message in messages):
        raise ValueError('slack_thread_not_found')


def find_delivered_reply(token, envelope, block_id, oldest, opener=urllib.request.urlopen):
    event = envelope['eventPayload']
    cursor, seen = '', set()
    deadline = time.monotonic() + 15
    for _ in range(10):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError('slack_lookup_timeout')
        query = {'channel': event['channelId'], 'ts': event['threadTs'], 'oldest': oldest,
                 'inclusive': 'true', 'limit': '200'}
        if cursor:
            query['cursor'] = cursor
        data = slack_call(token, 'conversations.replies', query=query, opener=opener,
                          timeout=max(0.1, min(10, remaining)))
        messages = data.get('messages')
        if not isinstance(messages, list):
            raise ValueError('slack_lookup_failed')
        for message in messages:
            if not isinstance(message, dict) or not isinstance(message.get('blocks', []), list):
                continue
            if any(isinstance(block, dict) and block.get('block_id') == block_id for block in message['blocks']):
                message_ts = message.get('ts')
                if not isinstance(message_ts, str) or not re.fullmatch(r'\d+\.\d{1,6}', message_ts):
                    raise ValueError('slack_lookup_failed')
                return message_ts
        cursor = data.get('response_metadata', {}).get('next_cursor', '').strip()
        if not cursor:
            return None
        if cursor in seen:
            raise ValueError('slack_lookup_failed')
        seen.add(cursor)
    raise ValueError('reply_lookup_limit')


def delivery_paths(config_path, identity):
    root = config_path.resolve().parent / '.slack-reply-state'
    root.mkdir(mode=0o700, exist_ok=True)
    root.chmod(0o700)
    return root / (identity + '.json'), root / (identity + '.lock')


def progress_paths(config_path, identity):
    root = delivery_paths(config_path, identity)[0].parent
    return root / ('progress-' + identity + '.json'), root / ('progress-' + identity + '.lock')


def _is_relay_message(message):
    blocks = message.get('blocks')
    if not isinstance(blocks, list):
        return False
    for block in blocks:
        if not isinstance(block, dict):
            continue
        bid = block.get('block_id')
        if isinstance(bid, str) and (bid.startswith('relay-delivery-') or bid.startswith('relay-progress-')):
            return True
    return False


def _ts_tuple(ts):
    sec, _, frac = str(ts).partition('.')
    return int(sec), int(frac.ljust(6, '0')[:6])


def check_thread_freshness(token, config, envelope, ack_thread_ts=None, folded_message_ts=None,
                           opener=urllib.request.urlopen):
    """Block blind final replies if owner replied, sender updated, or trigger was deleted after trigger time."""
    if not config.get('staleReplyGate'):
        return
    event = envelope.get('eventPayload') or {}
    channel = event.get('channelId')
    thread_ts = event.get('threadTs')
    message_ts = event.get('messageTs')
    if not (isinstance(channel, str) and isinstance(thread_ts, str) and isinstance(message_ts, str)
            and re.fullmatch(r'\d+\.\d{1,6}', message_ts)):
        return
    baseline = _ts_tuple(message_ts)
    ack_valid = isinstance(ack_thread_ts, str) and bool(re.fullmatch(r'\d+\.\d{1,6}', ack_thread_ts))
    query_oldest = message_ts
    if ack_valid:
        ack_tuple = _ts_tuple(ack_thread_ts)
        if ack_tuple > baseline:
            baseline = ack_tuple
            query_oldest = ack_thread_ts

    messages = []
    cursor, seen_cursors = '', set()
    has_more = False
    for _ in range(5):
        query = {
            'channel': channel, 'ts': thread_ts, 'oldest': query_oldest,
            'inclusive': 'true', 'limit': '200',
        }
        if cursor:
            query['cursor'] = cursor
        try:
            data = slack_call(token, 'conversations.replies', query=query, opener=opener)
        except (ValueError, OSError):
            return
        page = data.get('messages')
        if not isinstance(page, list) or not page:
            break
        messages.extend(page)
        has_more = bool(data.get('has_more'))
        next_cursor = (data.get('response_metadata') or {}).get('next_cursor', '')
        next_cursor = next_cursor.strip() if isinstance(next_cursor, str) else ''
        if not next_cursor or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    if not messages:
        return
    has_root = any(isinstance(m, dict) and m.get('ts') == thread_ts for m in messages)
    if not has_root:
        return
    folded = set(folded_message_ts or ())
    owner_id = (config.get('startReaction') or {}).get('userId')
    sender_id = event.get('senderUserId')

    trigger_msg = next((m for m in messages if isinstance(m, dict) and m.get('ts') == message_ts), None)
    trigger_deleted = (
        (trigger_msg is not None and trigger_msg.get('subtype') == 'tombstone')
        or (trigger_msg is None and message_ts != thread_ts and query_oldest == message_ts and not has_more)
    )

    owner_msgs = []
    sender_msgs = []
    latest_ts = message_ts
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        ts = msg.get('ts')
        if not isinstance(ts, str) or not re.fullmatch(r'\d+\.\d{1,6}', ts):
            continue
        if _ts_tuple(ts) > _ts_tuple(latest_ts):
            latest_ts = ts
        if _ts_tuple(ts) <= baseline:
            continue
        if ts in folded or _is_relay_message(msg):
            continue
        if msg.get('subtype') == 'tombstone':
            continue
        user = msg.get('user')
        summary = {'ts': ts, 'user': user or '', 'text': (msg.get('text') or '')[:200]}
        if owner_id and user == owner_id:
            owner_msgs.append(summary)
        elif sender_id and user == sender_id:
            sender_msgs.append(summary)

    if owner_msgs:
        raise StaleThreadError('owner_replied', latest_ts, owner_msgs)
    if trigger_deleted and not ack_valid:
        raise StaleThreadError('trigger_deleted', latest_ts, [])
    if sender_msgs:
        raise StaleThreadError('sender_updated', latest_ts, sender_msgs)


def progress_identity_for(config, issue_id, base_identity, task_id=None):
    # Share a single progress card per Issue so delegated multi-run wakeups update in-place and auto-delete cleanly.
    return delivery_identity(config, issue_id, None, 'issue-progress')


def legacy_task_progress_identity(config, issue_id, task_id=None):
    if isinstance(task_id, str) and re.fullmatch(UUID_PATTERN, task_id):
        return delivery_identity(config, issue_id, None, f'run-progress:{task_id}')
    return None


def render_progress_payload(config, envelope, text, block_id):
    event = envelope['eventPayload']
    if event.get('teamId') != config['teamId'] or not re.fullmatch(r'[CDG][A-Z0-9]+', event.get('channelId', '')):
        raise ValueError('invalid_reply_scope')
    if not re.fullmatch(r'\d+\.\d{1,6}', event.get('threadTs', '')):
        raise ValueError('invalid_thread')
    cleaned = ' '.join(text.strip().split())
    if not cleaned or len(cleaned) > 500:
        raise ValueError('invalid_progress_text')
    escaped = cleaned.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    footer = validate_display_name(config)
    blocks = [
        {'type': 'section', 'text': {'type': 'mrkdwn', 'text': f'⏳ {escaped}'}},
        {'type': 'context', 'block_id': block_id, 'elements': [{'type': 'mrkdwn', 'text': footer}]},
    ]
    return {
        'channel': event['channelId'],
        'thread_ts': event['threadTs'],
        'text': f'{cleaned}\n\n{footer}',
        'blocks': blocks,
        'unfurl_links': False,
        'unfurl_media': False,
    }


def upsert_progress_message(config_path, config, envelope, identity, text, dry_run=False, opener=urllib.request.urlopen):
    block_id = 'relay-progress-' + identity
    payload = render_progress_payload(config, envelope, text, block_id)
    if dry_run:
        return {'ok': True, 'dry_run': True, 'payload': payload}
    token = os.environ.get('SLACK_USER_TOKEN')
    if not token:
        raise ValueError('slack_user_token_missing')
    state_path, lock_path = progress_paths(config_path, identity)
    with delivery_lock(lock_path):
        existing = json.loads(state_path.read_text()) if state_path.exists() else None
        existing_ts = existing.get('messageTs') if isinstance(existing, dict) else None
        if isinstance(existing_ts, str) and re.fullmatch(r'\d+\.\d{1,6}', existing_ts):
            try:
                slack_call(token, 'chat.update', payload={
                    'channel': payload['channel'],
                    'ts': existing_ts,
                    'text': payload['text'],
                    'blocks': payload['blocks'],
                }, opener=opener)
                return {'ok': True, 'action': 'updated', 'channel': payload['channel'],
                        'message_ts': existing_ts, 'thread_ts': payload['thread_ts']}
            except ValueError:
                state_path.unlink(missing_ok=True)
        verify_reply_root(token, envelope, opener)
        data = slack_call(token, 'chat.postMessage', payload=payload, opener=opener)
        message_ts = data.get('ts')
        if not isinstance(message_ts, str) or not re.fullmatch(r'\d+\.\d{1,6}', message_ts):
            raise ValueError('slack_send_unverified')
        write_delivery_state(state_path, {
            'version': 1,
            'channel': payload['channel'],
            'threadTs': payload['thread_ts'],
            'messageTs': message_ts,
        })
        return {'ok': True, 'action': 'posted', 'channel': payload['channel'],
                'message_ts': message_ts, 'thread_ts': payload['thread_ts']}


def clear_progress_message(config_path, identity, token=None, opener=urllib.request.urlopen):
    """Best effort: delete any transient progress card so the final reply rings as a fresh message."""
    state_path, lock_path = progress_paths(config_path, identity)
    if not state_path.exists():
        return 'absent'
    resolved_token = token or os.environ.get('SLACK_USER_TOKEN')
    if not resolved_token:
        return 'unavailable'
    try:
        with delivery_lock(lock_path):
            if not state_path.exists():
                return 'absent'
            state = json.loads(state_path.read_text())
            channel = state.get('channel') if isinstance(state, dict) else None
            ts = state.get('messageTs') if isinstance(state, dict) else None
            if isinstance(channel, str) and isinstance(ts, str):
                try:
                    slack_call(resolved_token, 'chat.delete', payload={'channel': channel, 'ts': ts}, opener=opener)
                except ValueError as err:
                    if str(err) != 'slack_send_rejected':
                        return 'unavailable'
            state_path.unlink(missing_ok=True)
            return 'deleted'
    except Exception:
        return 'unavailable'


def attachment_delivery_paths(config_path, identity, attachment):
    # A changed comment order or another attachment must not bypass an earlier receipt.
    suffix = hashlib.sha256('\0'.join([identity, attachment['id']]).encode()).hexdigest()
    root = delivery_paths(config_path, identity)[0].parent
    return root / ('attachments-' + suffix + '.json'), root / ('attachments-' + suffix + '.lock')


def delivery_lock(lock_path):
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    handle = os.fdopen(fd, 'w')
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise ValueError('reply_delivery_busy')
    return handle


def read_delivery_state(state_path):
    if not state_path.exists():
        return None
    state = json.loads(state_path.read_text())
    if (not isinstance(state, dict) or state.get('version') != 1
            or state.get('phase') not in ('attempting', 'accepted', 'sent', 'rate_limited')):
        raise ValueError('invalid_delivery_state')
    if state['phase'] == 'attempting' and not re.fullmatch(r'\d+\.\d{6}', state.get('attemptedAt', '')):
        raise ValueError('invalid_delivery_state')
    if state['phase'] == 'attempting' and not re.fullmatch(r'\d+\.\d{6}', state.get('lookupFromTs', '')):
        raise ValueError('invalid_delivery_state')
    if state['phase'] in ('accepted', 'sent') and not re.fullmatch(r'\d+\.\d{1,6}', state.get('messageTs', '')):
        raise ValueError('invalid_delivery_state')
    if state['phase'] == 'rate_limited' and not re.fullmatch(r'\d+\.\d{6}', state.get('retryAt', '')):
        raise ValueError('invalid_delivery_state')
    return state


def write_delivery_state(state_path, state):
    fd, temporary = tempfile.mkstemp(prefix='.delivery-', dir=state_path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as handle:
            json.dump(state, handle, separators=(',', ':'))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, state_path)
        directory_fd = os.open(state_path.parent, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_attachment_state(state_path):
    if not state_path.exists():
        return None
    state = json.loads(state_path.read_text())
    if (not isinstance(state, dict) or state.get('version') != 1
            or state.get('phase') not in ('attempting', 'sent')):
        raise ValueError('invalid_attachment_delivery_state')
    if not re.fullmatch(r'\d+\.\d{6}', state.get('attemptedAt', '')):
        raise ValueError('invalid_attachment_delivery_state')
    if state['phase'] == 'sent':
        if (not isinstance(state.get('fileIds'), list) or not state['fileIds']
                or not all(isinstance(value, str) and re.fullmatch(r'F[A-Z0-9]+', value)
                           for value in state['fileIds'])):
            raise ValueError('invalid_attachment_delivery_state')
    return state


def download_task_attachments(config, attachments, directory, runner=subprocess.run):
    downloaded = []
    for item in attachments:
        item_dir = Path(directory) / item['id']
        item_dir.mkdir(mode=0o700)
        command = ['multica', '--server-url', config['serverUrl'], '--workspace-id', config['workspaceId'],
                   'attachment', 'download', item['id'], '--output-dir', str(item_dir)]
        result = runner(command, capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise ValueError('multica_attachment_download_failed')
        candidates = list(item_dir.iterdir())
        if len(candidates) != 1:
            raise ValueError('invalid_downloaded_attachment')
        path = candidates[0]
        metadata = path.lstat()
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1
                or metadata.st_size != item['size_bytes'] or path.name != item['filename']):
            raise ValueError('invalid_downloaded_attachment')
        path.chmod(0o600)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        downloaded.append({'path': path, 'sha256': digest, **item})
    return downloaded


def upload_task_attachments(config_path, config, envelope, identity, attachments,
                            runner=subprocess.run, token=None, opener=urllib.request.urlopen):
    file_ids, duplicate = [], True
    for attachment in attachments:
        result = upload_task_attachment(config_path, config, envelope, identity, attachment,
                                        runner, token, opener)
        file_ids.extend(result['file_ids'])
        duplicate = duplicate and result['duplicate']
    return {'duplicate': duplicate, 'count': len(file_ids), 'file_ids': file_ids}


def upload_task_attachment(config_path, config, envelope, identity, attachment, runner, token, opener):
    state_path, lock_path = attachment_delivery_paths(config_path, identity, attachment)
    with delivery_lock(lock_path):
        state = read_attachment_state(state_path)
        if state and state['phase'] == 'sent':
            return {'duplicate': True, 'count': len(state['fileIds']), 'file_ids': state['fileIds']}
        if state and state['phase'] == 'attempting':
            raise ValueError('slack_attachment_delivery_unknown')

        if not token:
            raise ValueError('slack_user_token_missing')

        slack_cli = config.get('slackCliPath')
        if (not isinstance(slack_cli, str) or not os.path.isabs(slack_cli)
                or not Path(slack_cli).is_file() or Path(slack_cli).is_symlink()):
            raise ValueError('invalid_slack_cli_path')
        with tempfile.TemporaryDirectory(prefix='.slack-attachments-', dir=Path.cwd()) as directory:
            downloaded = download_task_attachments(config, [attachment], directory, runner)
            # The body may have been sent in an earlier invocation; recheck before each upload.
            verify_reply_root(token, envelope, opener)
            command = [sys.executable, slack_cli, 'files_upload', '--as', 'user',
                       '--channel', envelope['eventPayload']['channelId'],
                       '--thread-ts', envelope['eventPayload']['threadTs']]
            for item in downloaded:
                command.extend(['--file', str(item['path']), '--sha256', item['sha256']])
            attempted_at = slack_timestamp()
            write_delivery_state(state_path, {'version': 1, 'phase': 'attempting',
                                              'attemptedAt': attempted_at})
            child_env = os.environ.copy()
            child_env['SLACK_USER_TOKEN'] = token
            child_env['SLACK_SKILL_ALLOWED_CHANNELS'] = envelope['eventPayload']['channelId']
            try:
                result = runner(command, capture_output=True, text=True, timeout=180, env=child_env)
            except (OSError, subprocess.SubprocessError):
                raise ValueError('slack_attachment_delivery_unknown') from None
            if result.returncode:
                try:
                    failure = json.loads(result.stdout)
                except (json.JSONDecodeError, TypeError):
                    failure = None
                if (isinstance(failure, dict) and failure.get('status') == 'failed'
                        and failure.get('retry_safe') is True):
                    state_path.unlink(missing_ok=True)
                    raise ValueError('slack_attachment_send_rejected')
                if isinstance(failure, dict):
                    known_files = [failure.get('current_file', {})]
                    known_files += failure.get('completed_files', []) if isinstance(failure.get('completed_files'), list) else []
                    known_ids = [item['id'] for item in known_files if isinstance(item, dict)
                                 and isinstance(item.get('id'), str) and re.fullmatch(r'F[A-Z0-9]+', item['id'])]
                    receipt = {'version': 1, 'phase': 'attempting', 'attemptedAt': attempted_at,
                               'fileIds': list(dict.fromkeys(known_ids))}
                    stage = failure.get('delivery_phase')
                    if stage in ('get_upload_url', 'bytes_upload', 'complete_upload'):
                        receipt['deliveryPhase'] = stage
                    write_delivery_state(state_path, receipt)
                raise ValueError('slack_attachment_delivery_unknown')
            try:
                report = json.loads(result.stdout)
            except (json.JSONDecodeError, TypeError):
                raise ValueError('slack_attachment_delivery_unknown') from None
            if not isinstance(report, dict):
                raise ValueError('slack_attachment_delivery_unknown')
            uploaded = report.get('uploaded')
            if not isinstance(uploaded, list) or any(not isinstance(item, dict) for item in uploaded):
                raise ValueError('slack_attachment_delivery_unknown')
            file_ids = [item.get('id') for item in uploaded]
            actor, channel = report.get('actor'), report.get('channel')
            if (report.get('operation_status') != 'succeeded' or len(file_ids) != 1
                    or not isinstance(actor, dict) or actor.get('selected') != 'user'
                    or actor.get('team_id') != config['teamId']
                    or not isinstance(channel, dict) or channel.get('id') != envelope['eventPayload']['channelId']
                    or report.get('thread_ts') != envelope['eventPayload']['threadTs']
                    or not all(isinstance(value, str) and re.fullmatch(r'F[A-Z0-9]+', value)
                               for value in file_ids)):
                raise ValueError('slack_attachment_delivery_unknown')
            write_delivery_state(state_path, {'version': 1, 'phase': 'sent',
                                              'attemptedAt': attempted_at, 'fileIds': file_ids})
            return {'duplicate': False, 'count': len(file_ids), 'file_ids': file_ids}


def slack_timestamp(now=None):
    value = time.time() if now is None else now
    seconds = int(value)
    return f'{seconds}.{int((value-seconds)*1_000_000):06d}'


def main(argv=None, opener=urllib.request.urlopen, runner=subprocess.run):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--issue-id', required=True)
    parser.add_argument('--comment-id')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--text-file')
    action.add_argument('--clear-start-reaction', action='store_true')
    action.add_argument('--session-status', choices=['processing', 'active', 'suspended'])
    action.add_argument('--progress', help='Post or update a transient single-line progress status deleted before final reply')
    parser.add_argument('--run-context-file')
    parser.add_argument('--github-context-file')
    parser.add_argument('--note', help='Short post-run tool-call receipt for the footer (falls back to defaultNotes when omitted)')
    parser.add_argument('--deliver-task-attachments', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--wakeup-run', action='store_true', help='Use the current verified scheduled run as a distinct delivery occurrence')
    parser.add_argument('--current-run', action='store_true',
                        help='Derive the trigger comment, scheduled wakeup and run statistics from MULTICA_TASK_ID')
    parser.add_argument('--interim', help='Send a retry-safe mid-run progress reply with this step key without locking out the final reply')
    parser.add_argument('--ack-thread-ts', help='Acknowledge newer Slack thread messages up to this ts after thread_changed_since_trigger')
    args = parser.parse_args(argv)
    adopt_task_env_file()
    if args.ack_thread_ts is not None and not re.fullmatch(r'\d+\.\d{1,6}', args.ack_thread_ts):
        raise ValueError('invalid_ack_thread_ts')
    if args.note is not None and not args.text_file:
        raise ValueError('invalid_cleanup_arguments' if args.clear_start_reaction else 'invalid_note_arguments')
    action_note = normalize_action_note(args.note)
    config_path = Path(args.config)
    config = json.loads(config_path.read_text())
    occurrence, source_kind, collected_context, supplement_ids = None, 'relay', None, []
    if args.interim is not None:
        if not args.text_file or not args.current_run:
            raise ValueError('invalid_interim_arguments')
        if not re.fullmatch(r'[A-Za-z0-9._-]{1,64}', args.interim):
            raise ValueError('invalid_interim_key')
    if args.progress is not None and not args.current_run:
        raise ValueError('invalid_progress_arguments')
    if args.current_run:
        if args.wakeup_run:
            raise ValueError('invalid_current_run_arguments')
        explicit_comment_id = args.comment_id
        resolved = resolve_current_run(
            config, args.issue_id, args.comment_id, os.environ.get('MULTICA_TASK_ID'), runner, True)
        if len(resolved) == 3:
            args.comment_id, args.wakeup_run, supplement_ids = resolved
        else:
            args.comment_id, args.wakeup_run = resolved
        if (explicit_comment_id is None and not args.wakeup_run and args.text_file
                and args.interim is None and supplement_ids):
            initial_id = delivery_identity(config, args.issue_id, args.comment_id, None)
            initial_state = read_delivery_state(delivery_paths(config_path, initial_id)[0])
            if initial_state and initial_state.get('phase') == 'sent':
                for cand_id in reversed(supplement_ids):
                    try:
                        _, cand_kind = read_reply_source(config, args.issue_id, cand_id, runner)
                    except ValueError:
                        continue
                    if cand_kind != 'relay':
                        continue
                    cand_identity = delivery_identity(config, args.issue_id, cand_id, None)
                    cand_state = read_delivery_state(delivery_paths(config_path, cand_identity)[0])
                    if not (cand_state and cand_state.get('phase') == 'sent'):
                        args.comment_id = cand_id
                        break
        if args.clear_start_reaction and args.wakeup_run:
            # A scheduled run has no start reaction of its own; it may still have set processing or progress.
            envelope, wk_comment_id, wk_occurrence = read_wakeup_source(
                config, args.issue_id, args.comment_id, os.environ.get('MULTICA_TASK_ID'), runner)
            result = {'ok': True, 'action': 'not_applicable'}
            if not args.dry_run:
                wk_identity = delivery_identity(config, args.issue_id, wk_comment_id, wk_occurrence)
                wk_prog_id = progress_identity_for(config, args.issue_id, wk_identity, os.environ.get('MULTICA_TASK_ID'))
                clear_progress_message(config_path, wk_prog_id, opener=opener)
                if wk_prog_id != wk_identity:
                    clear_progress_message(config_path, wk_identity, opener=opener)
                result['session_status'] = update_session_status(
                    config, envelope, args.issue_id, 'active', runner, opener)
            print(json.dumps(result))
            return
        if args.text_file and not args.run_context_file and not args.interim:
            collected_context = collect_run_context(args.issue_id, runner)
            args.run_context_file = collected_context
    if args.wakeup_run:
        if args.clear_start_reaction:
            raise ValueError('invalid_cleanup_arguments')
        envelope, args.comment_id, occurrence = read_wakeup_source(
            config, args.issue_id, args.comment_id, os.environ.get('MULTICA_TASK_ID'), runner)
    elif args.clear_start_reaction and args.comment_id:
        envelope, source_kind = read_reply_source(config, args.issue_id, args.comment_id, runner)
    else:
        envelope = read_source(config, args.issue_id, args.comment_id, runner)
    if args.interim is not None:
        task_id = os.environ.get('MULTICA_TASK_ID', '')
        occurrence = f'interim:{task_id}:{args.interim}' if occurrence is None else f'{occurrence}:interim:{args.interim}'
    if args.session_status:
        if args.dry_run:
            print(json.dumps({'ok': True, 'session_status': args.session_status, 'dry_run': True}))
        else:
            status = update_session_status(config, envelope, args.issue_id, args.session_status, runner, opener)
            print(json.dumps({'ok': status == args.session_status, 'session_status': status}))
        return
    if args.clear_start_reaction:
        if args.run_context_file or args.github_context_file or args.deliver_task_attachments:
            raise ValueError('invalid_cleanup_arguments')
        base_identity = delivery_identity(config, args.issue_id, args.comment_id, occurrence)
        prog_identity = progress_identity_for(config, args.issue_id, base_identity, os.environ.get('MULTICA_TASK_ID'))
        if source_kind in ('owner_comment', 'handoff'):
            # Only Relay messages get a start reaction; the root message's belongs to its own run.
            result = {'ok': True, 'action': 'not_applicable'}
            primary_error = None
        else:
            queued = 'dry_run' if args.dry_run else clear_queued_reaction(config, envelope, opener)
            offline = 'dry_run' if args.dry_run else clear_offline_reaction(config, envelope, opener)
            primary_error = None
            try:
                result = clear_start_reaction(config, envelope, args.dry_run, opener)
                if not args.dry_run:
                    result['queued_reaction'] = queued
                    if config.get('offlineReaction') is not None:
                        result['offline_reaction'] = offline
            except Exception as err:
                primary_error = err
                result = {}
        if not args.dry_run:
            progress_cleanup = clear_progress_message(config_path, prog_identity, opener=opener)
            legacy_prog = legacy_task_progress_identity(config, args.issue_id, os.environ.get('MULTICA_TASK_ID'))
            if legacy_prog and legacy_prog != prog_identity:
                legacy_cleanup = clear_progress_message(config_path, legacy_prog, opener=opener)
                if progress_cleanup == 'absent':
                    progress_cleanup = legacy_cleanup
            if progress_cleanup == 'absent' and prog_identity != base_identity:
                progress_cleanup = clear_progress_message(config_path, base_identity, opener=opener)
            if progress_cleanup != 'absent':
                result['progress_cleanup'] = progress_cleanup
            if supplement_ids:
                result['supplement_reactions'] = clear_supplement_reactions(
                    config, args.issue_id, supplement_ids, True, runner, opener)
            result['session_status'] = update_session_status(config, envelope, args.issue_id, 'active', runner, opener)
        if primary_error is not None:
            raise primary_error
        print(json.dumps(result))
        return
    identity = delivery_identity(config, args.issue_id, args.comment_id, occurrence)
    prog_identity = progress_identity_for(config, args.issue_id, identity, os.environ.get('MULTICA_TASK_ID'))
    if args.progress is not None:
        progress_result = upsert_progress_message(
            config_path, config, envelope, prog_identity, args.progress, args.dry_run, opener)
        print(json.dumps(progress_result, ensure_ascii=False))
        return
    block_id = 'relay-delivery-' + identity
    run_ctx = None
    try:
        run_ctx = parse_run_context(args.run_context_file, args.issue_id, os.environ.get('MULTICA_TASK_ID'))
    except (ValueError, OSError):
        if not collected_context:
            raise
        run_ctx = None  # Self-collected statistics are best effort; the reply still goes out.
    finally:
        if collected_context:
            shutil.rmtree(Path(collected_context).parent, ignore_errors=True)
    github_rows = github_footers(args.github_context_file, config)
    payload = render_reply(config, envelope, Path(args.text_file).read_text(), block_id,
                           github_rows=github_rows, run_context=run_ctx, action_note=action_note)
    attachments = None
    if args.deliver_task_attachments:
        attachments = task_attachments(config, args.issue_id, os.environ.get('MULTICA_TASK_ID'), runner)
    if args.dry_run:
        if attachments is not None:
            payload['attachment_count'] = len(attachments)
        print(json.dumps(payload, ensure_ascii=False))
        return
    token = os.environ.get('SLACK_USER_TOKEN')
    if not token:
        raise ValueError('slack_user_token_missing')
    state_path, lock_path = delivery_paths(config_path, identity)

    def finish(result):
        if attachments is not None:
            result['attachments'] = upload_task_attachments(
                config_path, config, envelope, identity, attachments, runner, token, opener)
        if args.interim is not None:
            result['interim'] = args.interim
            print(json.dumps(result, ensure_ascii=False))
            return
        if config.get('sessionStatus') is not None:
            result['session_status'] = update_session_status(config, envelope, args.issue_id, 'active', runner, opener)
        result['queued_reaction'] = clear_queued_reaction(config, envelope, opener)
        if config.get('offlineReaction') is not None:
            result['offline_reaction'] = clear_offline_reaction(config, envelope, opener)
        if supplement_ids:
            result['supplement_reactions'] = clear_supplement_reactions(
                config, args.issue_id, supplement_ids, False, runner, opener)
        print(json.dumps(result, ensure_ascii=False))

    with delivery_lock(lock_path):
        state = read_delivery_state(state_path)
        if state and state['phase'] == 'rate_limited':
            remaining = math.ceil(float(state['retryAt']) - time.time())
            if remaining > 0:
                raise SlackRateLimited(remaining)
        if state and state['phase'] == 'sent':
            finish({'ok': True, 'duplicate': True, 'channel': payload['channel'], 'message_ts': state['messageTs'],
                    'thread_ts': payload['thread_ts'], 'footer': payload['blocks'][-1]['elements'][0]['text']})
            return
        if state and state['phase'] == 'accepted':
            verified = find_delivered_reply(token, envelope, block_id, state['messageTs'], opener)
            if not verified:
                raise ValueError('slack_send_unverified')
            write_delivery_state(state_path, {'version': 1, 'phase': 'sent', 'messageTs': verified})
            finish({'ok': True, 'duplicate': True, 'channel': payload['channel'], 'message_ts': verified,
                    'thread_ts': payload['thread_ts'], 'footer': payload['blocks'][-1]['elements'][0]['text']})
            return
        if state and state['phase'] == 'attempting':
            existing = find_delivered_reply(token, envelope, block_id, state['lookupFromTs'], opener)
            if existing:
                write_delivery_state(state_path, {'version': 1, 'phase': 'sent', 'messageTs': existing})
                finish({'ok': True, 'duplicate': True, 'channel': payload['channel'], 'message_ts': existing,
                        'thread_ts': payload['thread_ts'], 'footer': payload['blocks'][-1]['elements'][0]['text']})
                return
            # Absence after an ambiguous POST is not proof that Slack did not commit it.
            raise ValueError('slack_delivery_unknown')
        verify_reply_root(token, envelope, opener)
        if args.interim is None:
            folded_ts = set()
            for sup_id in supplement_ids:
                try:
                    sup_env, sup_kind = read_reply_source(config, args.issue_id, sup_id, runner)
                    if sup_kind == 'relay':
                        ts = (sup_env.get('eventPayload') or {}).get('messageTs')
                        if isinstance(ts, str):
                            folded_ts.add(ts)
                except ValueError:
                    pass
            check_thread_freshness(token, config, envelope, args.ack_thread_ts, folded_ts, opener)
            clear_progress_message(config_path, prog_identity, token=token, opener=opener)
            legacy_prog = legacy_task_progress_identity(config, args.issue_id, os.environ.get('MULTICA_TASK_ID'))
            if legacy_prog and legacy_prog != prog_identity:
                clear_progress_message(config_path, legacy_prog, token=token, opener=opener)
            if prog_identity != identity:
                clear_progress_message(config_path, identity, token=token, opener=opener)
        attempted_at = slack_timestamp()
        lookup_from = slack_timestamp(time.time() - 300)
        write_delivery_state(state_path, {'version': 1, 'phase': 'attempting', 'attemptedAt': attempted_at,
                                          'lookupFromTs': lookup_from})
        try:
            data = slack_call(token, 'chat.postMessage', payload=payload, opener=opener)
        except SlackRateLimited as error:
            write_delivery_state(state_path, {'version': 1, 'phase': 'rate_limited',
                                              'retryAt': slack_timestamp(time.time() + error.retry_after)})
            raise
        except ValueError as error:
            if str(error) == 'slack_send_rejected':
                state_path.unlink(missing_ok=True)
            raise
        message_ts = data.get('ts')
        if not isinstance(message_ts, str) or not re.fullmatch(r'\d+\.\d{1,6}', message_ts):
            raise ValueError('slack_send_unverified')
        write_delivery_state(state_path, {'version': 1, 'phase': 'accepted', 'messageTs': message_ts})
        verified = find_delivered_reply(token, envelope, block_id, message_ts, opener)
        if not verified:
            raise ValueError('slack_send_unverified')
        write_delivery_state(state_path, {'version': 1, 'phase': 'sent', 'messageTs': verified})
        finish({'ok': True, 'duplicate': False, 'channel': data.get('channel'), 'message_ts': verified,
                'thread_ts': payload['thread_ts'], 'footer': payload['blocks'][-1]['elements'][0]['text']})


if __name__ == '__main__':
    try:
        main()
    except SlackRateLimited as error:
        print(json.dumps({'ok': False, 'error': 'slack_rate_limited', 'retryable': True,
                          'retry_after_seconds': error.retry_after}), file=sys.stderr)
        sys.exit(1)
    except StaleThreadError as error:
        print(json.dumps({
            'ok': False,
            'error': 'thread_changed_since_trigger',
            'reason': error.reason,
            'latest_ts': error.latest_ts,
            'new_messages': error.new_messages,
            'hint': (
                'Read the new Slack thread messages before replying. '
                'If no reply is needed, run --clear-start-reaction; '
                f'otherwise update the reply and re-run with --ack-thread-ts {error.latest_ts}.'
            ),
        }, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        # Never echo HTTP bodies, command output, authorization headers or private source content.
        message = str(error) if type(error) is ValueError and re.fullmatch(r'[a-z_]+', str(error)) else 'reply_failed_verify_before_retry'
        print(json.dumps({'ok': False, 'error': message}), file=sys.stderr)
        sys.exit(1)
