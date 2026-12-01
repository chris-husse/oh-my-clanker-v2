"""The scripted owner: drives a multi-turn conversation with a pipeline skill (`/omc2:brainstorm`, `/omc2:design`),
answering each of the agent's finals from a script of `(regex, reply)` pairs, else from a persona.

    conv = Owner([(r'what do you have in mind', 'Exactly the brief.')], persona=POLICY,
                 done_re=r'design doc is committed').run(c, '/omc2:brainstorm tasks/json-flag.md')
    conv.done, conv.final, conv.replies, conv.transcript.calls

`run` starts the conversation with `claude_turn(c, first_prompt)`, then for every final that does not match `done_re`
(default `DONE_RE`) picks the reply: the first pair of the script whose regex matches the final (`re.search`,
case-insensitive, `.` matching newlines), else, with a persona, one `claude -p` call (sonnet, no tools, no session
saved, a fresh process outside the project: `persona_command`) given the persona's policy and the agent's last
message; and resumes the session (`--resume <session id>`) with it. A final that neither answers raises `Unanswered`
(an AssertionError: the scenario fails) naming its last 400 characters. The run also stops at `max_turns` claude turns
and after a turn that failed (a non-zero exit or `is_error`): `Conversation.done` is False and `stopped` says why.
`turn_limit` is each turn's own `--max-turns` (a pipeline turn starts terminals and reads much); `resume` a session the
first prompt continues (the design phase in the brainstorm's session); every other keyword goes to `claude_turn` as
given.

Every turn's files stay in `<artifacts>/turns/<n>/` (`claude_turn`), the persona calls in `<artifacts>/owner/<k>/`,
and the exchange, prompt and final per turn, in `<artifacts>/conversation.md`. `Conversation.transcript` is the
merged Transcript: a resumed session appends to one file (NOTES-claude-cli.md), so each session's latest turn holds
all of it, and the merge loads those files once.
"""
import re
import shlex

from harness import report
from harness.drivers import _json_object, claude_turn
from harness.transcript import Transcript

DONE_RE = r'committed|design doc'
TAIL = 400  # the characters of an unanswered final the failure names
TURN_LIMIT = 150  # each turn's --max-turns
PERSONA_MODEL = 'sonnet'
PERSONA_CWD = '/tmp'  # no project: the project's instructions and skills are the agent's, not the owner's
PERSONA_TIMEOUT = 300
# the persona is the owner, not an agent: no user settings (so none of tester's plugins, whose SessionStart hook would
# put superpowers' instructions in its context: a probe in task 25's fix round saw them with a plain call and not with
# these) and no skills; run in PERSONA_CWD, which has no project settings
ISOLATION = ('--setting-sources', 'project', '--disable-slash-commands')
ASK = 'Reply as the owner, one short message: the reply only, no preamble.'


class Unanswered(AssertionError):
    """A final the script does not answer, with no persona (or a persona that answered nothing); `conversation`
    holds the turns so far."""

    def __init__(self, message, conversation):
        super().__init__(message)
        self.conversation = conversation


class Conversation:
    """`turns` (each a drivers.Turn), `transcripts` (each turn's own), `final` (the last turn's), `replies` (the
    owner's, in order, each `(source, text)`, source `script` or `persona`), `done` (the last final matched
    `done_re`), `stopped` (`done`, `max_turns <n>`, `turn <n> …`, or `unanswered`)."""

    def __init__(self, turns, replies, *, done=False, stopped=''):
        self.turns = list(turns)
        self.transcripts = [t.transcript for t in self.turns]
        self.final = self.turns[-1].final if self.turns else ''
        self.replies = list(replies)
        self.done = done
        self.stopped = stopped

    @property
    def transcript(self):
        """The merged Transcript: per session id the files of its latest turn (which hold its earlier turns), every
        session's in one load."""
        latest = {}
        for turn in self.turns:
            latest[turn.session_id] = turn.transcript.files
        return Transcript.load([f for files in latest.values() for f in files])


class Owner:
    def __init__(self, script, persona=None, *, done_re=DONE_RE):
        self.script = [(re.compile(p, re.IGNORECASE | re.DOTALL), reply) for p, reply in script]
        self.persona = persona
        self.done = re.compile(done_re, re.IGNORECASE | re.DOTALL)

    def pick(self, final):
        """`('script', reply)` of the first pair whose regex matches `final`; None."""
        return next((('script', reply) for p, reply in self.script if p.search(final or '')), None)

    def run(self, c, first_prompt, *, model='sonnet', max_turns=60, turn_limit=TURN_LIMIT, resume=None,
            **claude_kwargs):
        turns, replies, prompt = [], [], first_prompt
        while True:
            turn = claude_turn(c, prompt, model=model, max_turns=turn_limit, resume=resume, **claude_kwargs)
            turns.append(turn)
            final = turn.final or ''
            _log(c, len(turns), prompt, final, replies[-1][0] if len(turns) > 1 else 'first prompt')
            if turn.code != 0 or turn.data.get('is_error'):  # first: a failed turn is never done, whatever it says
                return Conversation(turns, replies, stopped=f'turn {len(turns)} exited {turn.code} '
                                                            f'({turn.data.get("subtype")})')
            if self.done.search(final):
                return Conversation(turns, replies, done=True, stopped='done')
            if len(turns) >= max_turns:
                return Conversation(turns, replies, stopped=f'max_turns {max_turns}')
            picked = self.pick(final)
            if picked is None and self.persona:
                text = persona_reply(c, self.persona, final)
                picked = ('persona', text) if text.strip() else None
            if picked is None:
                conv = Conversation(turns, replies, stopped='unanswered')
                raise Unanswered(f'the owner has no answer to turn {len(turns)} (no pattern matched'
                                 f'{", the persona answered nothing" if self.persona else ", no persona"}); its last '
                                 f'{TAIL} characters:\n{final[-TAIL:]}', conv)
            replies.append(picked)
            prompt, resume = picked[1], turn.session_id


def persona_command(persona, message, *, model=PERSONA_MODEL):
    """The shell command of the persona's call: `claude -p` with no tools, no saved session and `ISOLATION`, its prompt
    the policy, the agent's last message and `ASK`."""
    if 'haiku' in model.lower():
        raise ValueError(f'persona: model {model!r}: the e2e suite never uses a Haiku-class model')
    prompt = (f'{persona}\n\nThe agent working for you wrote this message to you:\n\n<message>\n{message}\n'
              f'</message>\n\n{ASK}')
    argv = ['claude', '-p', '--model', model, '--output-format', 'json', '--tools', '', '--no-session-persistence',
            '--max-turns', '2', *ISOLATION, '--', prompt]
    return f'exec {shlex.join(argv)} < /dev/null'


def persona_reply(c, persona, message):
    """The persona's reply to `message` (its JSON `result`; '' when there is none), the call's prompt and reply kept
    in `<artifacts>/owner/<k>/`."""
    k = getattr(c, '_omc2e_persona', 0) + 1
    c._omc2e_persona = k
    folder = c.artifacts / 'owner' / str(k)
    folder.mkdir(parents=True, exist_ok=True)
    cmd = persona_command(persona, message)
    report.write_redacted(folder / 'message.txt', message + '\n')
    r = c.exec(cmd, check=False, timeout=PERSONA_TIMEOUT, cwd=PERSONA_CWD)
    report.write_redacted(folder / 'claude.json', r.out)
    report.write_redacted(folder / 'claude.err', r.err)
    data = _json_object(r.out)
    reply = data.get('result') if isinstance(data.get('result'), str) and not data.get('is_error') else ''
    report.write_redacted(folder / 'reply.txt', reply + '\n')
    return reply.strip()


def _log(c, n, prompt, final, source):
    with open(c.artifacts / 'conversation.md', 'a', encoding='utf-8') as f:
        f.write(report.redact(f'## turn {n}\n\n### owner ({source})\n\n{prompt}\n\n### agent\n\n{final}\n\n'))

