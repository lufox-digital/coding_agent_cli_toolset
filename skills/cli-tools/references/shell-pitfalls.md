<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
<!-- SPDX-FileCopyrightText: Lufox Digital GmbH -->

# Shell Pitfalls

Shell constructs that report success, or emptiness, that is not real. Each one
below was hit in practice and then measured (bash 5.2, GNU grep 3.11,
ugrep 7.8.4, gh 2.98, npm 12); `tests/test_shell_pitfalls.py` re-runs the bash
ones. The common thread: **a status or a count is evidence only if the command
behind it actually ran and could have answered differently.**

## Contents

- Exit status
- Pipes and SIGPIPE
- Capturing output
- Reading records
- Quoting and expansion
- Signals and process groups
- Files written in place
- grep in the agent shell is ugrep
- Tool-specific traps

## Exit status

**`set -e` aborts on a failed command substitution before your diagnostic.**
`set -euo pipefail; v=$(false); echo "diagnose"` exits 1 and prints nothing.
Put the assignment in the condition, where `set -e` does not apply:

```bash
if ! v=$(some_cmd); then echo "some_cmd failed" >&2; exit 1; fi
[ -n "$v" ] || { echo "some_cmd printed nothing" >&2; exit 1; }
```

**`cond && action` as the last statement of a function returns 1 when `cond`
is false** — the normal path — and under `set -e` that kills the caller with
no output. Write `if cond; then action; fi`.

**`if ! cmd; then rc=$?` gives the negated status** (0 or 1), not the
command's. Use `rc=0; cmd || rc=$?`.

**The last command decides the status.** `cmd; echo done` reports 0 whatever
`cmd` did; so does `cmd | wc -l`, which also prints `0` when `cmd` failed
(`git -C /nonexistent ls-remote … | wc -l` → `0`, reading as "no branches").
Capture `rc=$?` first, and count only after the producing command succeeded.

**A verdict filter is not a gate.** `run_tests | grep -E 'SUCCESS|FAILURE' &&
git push` pushes on FAILURE: grep exits 0 because it matched a word. And
`n=$(… | grep -c x) && push` never pushes on zero matches, because `grep -c`
exits 1 when it counts 0 — while `n` still holds a plausible `0`. Gate on the
producing command's own status, or on the success token alone
(`grep -q '^SUCCESS'`).

**Start a call with several steps with `set -o pipefail`.** Otherwise the status of
`producer | filter` is the one of `filter`. Three cases need more:

- A `git` command that changes the state (`push`, `commit`, `rebase`, `worktree add`)
  gets a call of its own, without a pipe.
- After a step that cannot be undone, an extraction must not end the call. A `grep`
  without a match exits 1 and, with `set -e`, stops the script although the publish
  already happened. Write `grep … || true`, or use a second call, and try the
  case without a match once.
- `cmd | tail` prints nothing until `cmd` ends, so a long run looks hung. Write the
  output to a file and read the file.

**`a | grep x || true` also forgives a failure of `a`.** The `|| true` is meant for a
`grep` without a match, but it covers the whole pipeline. If `old` is missing,
`comm -13 old new` fails, while `comm -13 old new | grep '^env' >>added || true`
exits 0 and adds nothing, which reads as "nothing new". Where the result decides
something, write the output of the first command to a file, and accept only the
status 1 of `grep`:

```bash
comm -13 old new >diff || exit 1
{ grep '^env' diff || [ $? -eq 1 ]; } >>added || exit 1   # 1 is "no match"
```

The redirection stands outside the braces, because a file `added` that cannot be
opened gives the status 1 too. After a step that cannot be undone, do not use these
two lines, because they end the call. Use the `|| true` from the list, and read an
empty result as "unknown".

**A test run needs the exit status and the number of results.** `grep -c '^FAIL'` on
a log that ends in the middle prints `0`. Compare the number of result lines with the
number of cases in the test file: a gap means that the run stopped early. A frequent
cause is a payload such as `$(( … ))` inside double quotes under `set -u`, which the
test script itself expands. Put it into single quotes.

**`set -e` is off inside anything whose status is tested.** A function called
as `f || …`, `f && …` or `if f` runs its whole body without `set -e`:
`bash -c 'set -e; f() { false; echo after-false; }; f || echo handled'`
prints `after-false` and exits 0, while a bare `f` stops at `false`. A test
harness that wraps each variant in a function and calls it that way, or pipes
it into a filter, therefore measures the harness: the failing variant reports
success. Run one case per `bash -c` with the options of the script under
test, capture the status, and treat a missing last line as the abort:

```bash
bash -c 'set -eo pipefail; <case>; echo REACHED'; rc=$?
```

## Pipes and SIGPIPE

**Under `pipefail`, a reader that stops early turns a match into a failure.**
`grep -q`, `head -1`, `awk '… {exit}'` and `sed -n '…q'` close the pipe at the
first hit; a writer with more to send dies of SIGPIPE, and `pipefail` makes its
141 the pipeline's status. With `t` holding 100,000 lines,
`set -o pipefail; printf '%s\n' "$t" | grep -q y` returned 141 in 8 of 8
runs — "not found", *because* it found something on line 1. Input that fits
the 64 KB pipe buffer, or a match only at the very end, usually passes, which
is why the bug survives testing. Hand the text over as a herestring instead —
it is not a pipeline:

```bash
out=$(producer)
grep -q pattern <<<"$out"     # 0 in 5 of 5 runs on the same input
```

## Capturing output

**`$(…)` strips every trailing newline.** Round-tripping a file through a
variable (`x=$(cat f); printf '%s' "$x" > f`) drops the final newline — a
1-byte difference that fails a byte-exact comparison. Write the producing
command straight to the file. The JavaScript REPL of Claude Code does the same:
`.text()` and `.stdout` of a `$` result have no trailing newline. So restore a file
with `git restore --source=REF -- PATH`, which keeps its bytes and its executable
bit, never with `write()` of a result.

**`2>&1` inside a capture mixes warnings into the value.**
`ts=$(git show -s --format=%cI HEAD 2>&1)` holds the warning text whenever git
prints one and still exits 0. Capture stderr separately:
`ts=$(cmd 2>"$errfile")`.

**`curl -f` still prints its `-w` write-out on an HTTP error.**
`curl -fsSL -o /dev/null -w '%{url_effective}' <url>` exits 22 on a 404 and
prints the URL anyway, so a captured redirect target looks valid. Check the
exit status, and the shape of what came back.

## Reading records

**`IFS=$'\t' read` collapses empty fields.** Tab is IFS whitespace, and runs of
whitespace collapse however narrowly IFS is set: `a<TAB><TAB>b` reads as
`x=a y=b z=` — a column shift. Separate fields with a non-whitespace character
such as the ASCII unit separator `\037` (emit with jq `join("\u001f")`, read
with `IFS=$'\037'`): `x=a y= z=b`.

**A file name from a directory that other accounts can write is foreign input.** A
name can hold a line break or an escape sequence. `find -print` then writes a second
line, which the next command reads as a record of its own, and a terminal runs the
sequence when somebody prints the list. In a check that runs as root, an ordinary
account could add a line that way and stop each later run. Separate the names with
NUL, and replace every byte that is no printable ASCII character:

```bash
find "$dir" -type f -print0 | LC_ALL=C tr '\0\001-\037\177-\377' '\n[?*]' >list
```

Such a list is only for people, because two different names can give the same line.
To compare or open the files, use the NUL-separated output itself: GNU `sort -z` and
`comm -z`, or `while IFS= read -r -d '' f`.

**`while read` skips a last line without a newline.** `printf 'a\nb' | while
read -r l` sees only `a`. Use `while read -r l || [ -n "$l" ]`.

**awk counts a lone `\r` as a field.** The default field separator splits on
blanks and tabs only, so in a file with CRLF line ends a blank line is `\r` with
`NF=1`, and a `NF` test for "first non-empty line" picks it. A body written on
Windows was refused that way by a check that read the line after a heading
(mawk 1.3.4 and gawk 5.2.1 alike). Strip the CR before anything else reads the
record: `awk '{sub(/\r$/, "")} … NF …'` — the assignment re-splits, `NF=0`.

**`for x in $var` splits and globs.** With `var='a*'` in a directory holding
`aa` and `ab`, the loop runs over `aa ab`, not `a*`. Split with
`read -ra arr <<<"$var"` and loop over `"${arr[@]}"`.

## Quoting and expansion

**Double quotes hand `$name` to the shell before the tool sees it.**
`grep "total: $sum"` searches for `total: ` when `sum` is unset and matches far
more than intended. A jq filter in double quotes fails the same way, loudly:
`jq ".x.\$ref"` reaches jq as `.x.$ref` and stops with
`syntax error, unexpected BINDING`. Single-quote patterns and program text.

**An unquoted heredoc executes backticks and `$(…)`.** `cat <<EOF` with
`` `echo RAN` `` in the body prints `RAN`; a commit message or PR body written
that way runs the commands it merely mentions. Quote the delimiter:
`<<'EOF'`.

**A Makefile recipe expands `$` before the shell sees it.** In a recipe,
`spec=pkg@1.2; echo ${spec#*@}` reaches the shell as `echo ` — make reads
`${spec#*@}` as one of its own variables, finds none and substitutes nothing,
without a warning. Double the dollar for shell expansion (`$${spec#*@}`,
`$$HOME`); make's own variables keep a single `$`. `make -n <target>` prints
the commands as the shell will receive them.

**A same-line assignment reads the old value.**
`export A=$(cat token) B=$A` sets `B` to the empty string: the shell expands
`$A` before the assignment to its left takes effect. Use two statements.

**`bash -s` reads its script from stdin, and so does every command in it.**
In `ssh host 'bash -s' <<'EOF' … EOF`, a command that reads stdin (`cat`,
`mysql`, `docker exec -i`) swallows the rest of the script, which then never
runs — no error. Give such commands `</dev/null`, or copy the script over and
run it as a file.

## Signals and process groups

**`timeout(1)` runs its command in a process group of its own** (GNU
coreutils; `--foreground` keeps the caller's group). A signal sent to a
script's process group — `kill -TERM -- -$PGID` — therefore does not reach the
command, and a `kill -TERM 0` inside the command does not reach the caller. A
signal sent to `timeout` itself is different: it forwards it to the command, and
at an interactive prompt `timeout` leads the job, so Ctrl-C still arrives that
way. The trap:
`bash -c 'trap "echo got" TERM; timeout 5 bash -c "kill -TERM 0"'` prints
nothing from the trap. It matters most in tests of interruption handling: a
test that makes a generator under `timeout` kill "its group" never interrupts
the code under test, and passes against code with no cleanup at all. Signal
the caller's process group instead, and wait for the command to finish before
asserting, because it outlives the signal.

**`pkill -f <pattern>` also matches the shell that runs it (Linux).** `-f`
matches the whole command line, and the pattern is part of the command line
of the `bash -c`, script or agent shell call that issues it: with procps-ng,
`bash -c 'pkill -f zz_probe; echo after'` kills its own shell — exit 143, no
`after` — whether or not anything else matched. BSD `pkill` (macOS, FreeBSD)
leaves its own ancestors out of the match unless given `-a`, so the same line
prints `after` there. Anchor the pattern to the target's full command line
(`bash -c 'sleep 1234 & pkill -f "^sleep 1234$"; echo after'` prints
`after`), or list first with `pgrep -af <pattern>` (procps; `pgrep -lf` on
BSD), which shows the wrapper shells too, confirm each pid with
`ps -o args= -p <pid>`, and kill by pid.

## Files written in place

**`cmd > file` truncates `file` before `cmd` starts.** A failing `cmd` leaves
it empty (0 bytes). Write to a temporary file, check the status and the
content, then move it into place.

**A message of success is no proof of a change.** In a script,
`text.replace(old, new)` returns the text unchanged when `old` does not occur, and the
`print("patched")` after it runs anyway. Check that `old` occurs as often as you
expect, take it out of the file instead of typing it, and read the diff. The same holds for each file
that a tool says it wrote: check that it exists, is not empty and holds the change.

**A loop reads the files of an earlier run, or its own report.** `round_*.out` also
matches the results of yesterday, and a report that is written into the searched
directory matches in the next pass. Give each run a new empty directory
(`run=$(mktemp -d)`) and write the report somewhere else. Check that a loop variable is
not empty before it becomes part of a file name.

**A relative path breaks after `cd`.** A loop that changes the directory for each item
writes `../log` to another place each time. Take the absolute path first:
`log="$PWD/log"`.

**A format check passes an empty artefact.** `gzip -t` accepts the 20-byte
stream that `: | gzip` writes, so `mysqldump … 2>/dev/null | gzip > db.sql.gz`
with a client that was refused access produces a file that tests as valid —
and without `pipefail` the pipeline exits 0 as well. Keep stderr of a step
whose output you are about to trust, and check a plausible size plus the
artefact's own end marker: a complete `mysqldump` or `mariadb-dump` ends with
`-- Dump completed on …` (`zcat db.sql.gz | tail -n 1`).

**`sed -i` exits 0 when nothing matched.** A pattern with the wrong
indentation leaves the file unchanged and reports success. Read the result
(`grep -n`, `git diff`), never the exit code.

**Replacing a whole line discards the syntax of the old value.**
`sed -i 's|^IMAGE_TAG=.*|IMAGE_TAG=84|' .env` writes exactly `84`, also when
the old line was `IMAGE_TAG=:82` because the compose file concatenates it
(`image: app${IMAGE_TAG}`): the result names the image `app84`, not the tag
`app:84`, and nothing that leaves `.env` alone notices before the next
`docker compose up`. Print the old value first (`grep '^IMAGE_TAG=' .env`),
look at how the variable is consumed (`grep -rn 'IMAGE_TAG' compose*.yml`),
and shape the new value after the old one.

**A default ACL on the directory overrides `umask`.** In a directory with a
default ACL (a `+` after the mode in `ls -ld`), a file created under
`umask 077` takes its mode and named entries from the ACL instead:
`-rw-rw-r--`, readable by the group, with a freshly generated password in it.
For a file that will hold a secret, create it empty and private first, then
write: `install -m 600 /dev/null "$f"`. GNU coreutils copies the empty ACL of
`/dev/null`, so nothing is inherited; uutils coreutils, the default
`coreutils` from Ubuntu 26.04 on (`install --version` names it), does not,
and the file keeps the inherited entries, masked to `---` by the mode. Follow
it with `setfacl -b "$f"` wherever `setfacl` exists. A `chmod 600` on a file
that already exists only masks the inherited entries; `setfacl -b "$f"`
removes them.
Confirm with `stat -c %A "$f"` and `getfacl -cpn "$f"`, not by trusting the
umask.

## grep in the agent shell is ugrep

In Claude Code's Bash tool, `grep` is a shell function that runs the bundled
**ugrep** (7.8.4 here) with `--ignore-files --hidden -I` and `.git` excluded.
Scripts started with their own shebang get the system grep instead (GNU grep
3.11 here) — so a pattern checked interactively can behave differently inside
the script. `type -t grep` says which one a shell has. The differences that
bite:

- **Recursive search skips `.gitignore`d and binary files.** In a repository
  whose `.gitignore` lists `secret.txt`, `grep -rl needle .` returns only the
  tracked match; `/usr/bin/grep` returns both. Use `/usr/bin/grep` (or
  `rg --no-ignore`) when ignored files matter.
- **`grep -q -v` returns the wrong status.** For input holding a line that
  does not match, `grep -q -v '|completed|'` exits 1 under ugrep and 0 under
  GNU grep, so "is anything still open?" answers "no". Count instead:
  `grep -c -v … ` or `awk`, and compare the number.
- **`$` in the middle of a pattern is an anchor, not a literal.**
  `grep -c 'x $ROOT'` on the line `x $ROOT y` counts 0 under ugrep and 1
  under GNU grep. Escape it: `'x \$ROOT'`.
- **Two wide bounded wildcards exceed ugrep's complexity limit.**
  `grep -oE '.{0,60}needle.{0,60}'` exits 2 with `exceeds complexity limits`
  on any input — it fails while compiling the pattern; `.{0,40}…{0,40}` and a
  single `needle.{0,400}` pass. Use `-P`, which compiles it, or one bound.
- **An empty alternative inside a group is an error**: `grep -E 'a(x|)b'`
  exits 2 with `empty (sub)expression`, `-P` included. Fill the branch: `a(x)?b`.

## Tool-specific traps

**`--help` can start an unknown script.** Many small scripts take an unknown argument
for no argument and then run their normal mode, which often writes. Read a script that
you do not know before you call it.

**Output that seems to be missing.** Write it to a file once and read that file. Do not
send a series of `echo` probes or a base64 round trip.

**`npx` runs a package's binary only when both share a name.**
`npx --yes typescript@5 tsc` fails with
`could not determine executable to run`; `npx --yes -p typescript@5 tsc`
works. The failure matters most when the output is then counted:
`grep -c 'error TS'` on the failed run prints `0`, which reads as a clean
type check from a checker that never ran.

**`rg` without a path searches stdin when stdin is not a terminal.** In a
script, a pipeline or an agent's shell, `rg -l needle` waits on stdin — or
searches whatever is piped in and reports `<stdin>` — instead of the current
directory. Always pass the path: `rg -l needle .`.

**`gh api --jq` on an error still prints something.** On a 404, gh 2.98 writes
the error body (`{"message":"Not Found",…}`) to stdout and exits 1, so
`[ -n "$(gh api … --jq .name 2>/dev/null)" ]` is true for a repository that
does not exist. Test the exit status: `if gh api … >/dev/null 2>&1`.

**`gh` picks its host from `GH_HOST` or the enclosing repository.** Inside a
checkout of a GitHub Enterprise or other host, `gh api repos/o/r` goes there.
Pin it: `gh api --hostname github.com …`.

**Redirect `HOME` for one command, never for the shell.** `HOME="$tmp" cmd`
changes it for `cmd` alone; `export HOME="$tmp"` changes it for every later
command in that shell, and each tool that keeps its configuration or login
under `$HOME` then behaves as on a fresh machine: after the export,
`gh auth status` reports no login (exit 1) — a failure that reads like a
broken request, not like a moved home directory.

**`uv python find` does not read `UV_PYTHON`; `uv run` does.** With
`UV_PYTHON=3.12`, `uv run --no-project python -c …` runs 3.12, while
`uv python find` without an argument answers from elsewhere — an active
virtual environment, a `.python-version`, or uv's default (uv 0.13.6).
`uv python find 3.12` resolves 3.12, but only echoes the request. A check
that should prove which interpreter `uv run` uses has to run `uv run`, or
assert on `UV_PYTHON` itself. The `python-version` input of
`astral-sh/setup-uv` sets `UV_PYTHON` for the rest of the job, so the same
applies in CI.

**`ssh -G <name>` succeeds for any name.** It exits 0 and prints a full
configuration for a host that appears in no config file, with `hostname` set
to the name itself, so its exit status does not say whether an alias exists.
Compare the resolved target with a run that ignores all configuration:

```bash
f='^(hostname|user|port|proxyjump) '
diff <(ssh -G web1 | grep -E "$f") <(ssh -F /dev/null -G web1 | grep -E "$f")
```

No difference means no config file changes these four fields for `web1`;
a block that sets only, say, `IdentityFile` does not show, so add the
settings you care about to the pattern. Unlike a grep of the config file,
this follows `Include` files, `Match` blocks and case-insensitive keywords.
Instructions written for someone else's machine spell the target out
(`ssh user@host -J user@jumphost`) and are tested with `-F /dev/null`.

**A script named after a standard-library module shadows it.** Python puts
the script's directory first on `sys.path`, so a scratch `json.py` or
`inspect.py` next to a script replaces the real module for every script run
from there, including imports deep inside libraries. Prefix scratch files
with their task (`release_inspect.py`), or run with `python3 -I`, which drops
the script's directory from the path.

**Sourcing a `.env` exports git's identity variables.** `set -a; . ./.env`
with `GIT_AUTHOR_NAME`/`GIT_AUTHOR_EMAIL` placeholders makes the next commit
in that shell use them, whatever `git config` says. Commit through
`env -u GIT_AUTHOR_NAME -u GIT_AUTHOR_EMAIL -u GIT_COMMITTER_NAME -u GIT_COMMITTER_EMAIL git commit …`,
and check `git log -1 --format='%an <%ae>'` afterwards.

**A file for `EnvironmentFile=` of systemd is no shell script.** systemd takes the
rest of the line as the value, so `OPTIONS=--level 1` needs no quotes there. A shell
that reads the file with `. ./service.env` runs `1` as a command, leaves `OPTIONS`
unset, and goes on. Read the one value that you need:
`sed -n 's/^OPTIONS=//p' service.env`. This is the raw text: systemd also removes outer
quotes, trailing spaces and backslashes, and takes the last line of a repeated name.

**`journalctl --since "18:05"` over ssh means the clock of the server.** Many servers
run in UTC. A time that lies in the future there prints `-- No entries --` and exits
0, which looks like a quiet service. Give a distance (`--since=-15min`), or name the zone. Quote the whole
remote command, because ssh joins its arguments and the remote shell splits them again:
`ssh HOST 'journalctl --since "2027-01-01 18:05 UTC"'`.

**`git archive` is the release tree, not the working tree.** Paths marked
`export-ignore` in `.gitattributes` — often `tests/` — are left out silently.
Copy with `git worktree add`, or `tar --exclude=.git`, when you need the whole
checkout.
