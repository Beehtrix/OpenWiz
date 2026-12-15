#!/bin/sh
set -eu
case "$#:${1:-}" in
  0:|1:--fixtures-only) ;;
  *) echo "usage: sh .githooks/test.sh [--fixtures-only]" >&2; exit 2 ;;
esac

root="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL="$tmp/gitconfig"
unset WIZ_BUILT_BY GIT_AUTHOR_NAME GIT_AUTHOR_EMAIL GIT_COMMITTER_NAME GIT_COMMITTER_EMAIL GIT_CONFIG_COUNT
git config --global user.name synthetic
git config --global user.email synthetic@users.noreply.github.com

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

work="$tmp/work"
remote="$tmp/remote.git"
git init -q -b main "$work"
git init -q --bare "$remote"
git -C "$work" commit --allow-empty -qm 'Synthetic root'
public_root="$(git -C "$work" rev-parse HEAD)"
git -C "$work" commit --allow-empty -qm 'Synthetic anchor'
base="$(git -C "$work" rev-parse HEAD)"
git -C "$remote" fetch -q "$work" 'HEAD:refs/heads/topic' 'HEAD:refs/heads/keep'

mkdir -p "$tmp/.githooks" "$tmp/tools/privacy-check"
cp "${PRE_PUSH_HOOK:-$root/.githooks/pre-push}" "$tmp/.githooks/pre-push"
chmod +x "$tmp/.githooks/pre-push"
if [ -e "${COMMIT_MSG_HOOK:-$root/.githooks/commit-msg}" ]; then
  cp "${COMMIT_MSG_HOOK:-$root/.githooks/commit-msg}" "$tmp/.githooks/commit-msg"
  chmod +x "$tmp/.githooks/commit-msg"
fi
cp "$root"/tools/privacy-check/*.py "$tmp/tools/privacy-check/"
sed -e "s/^PUBLIC_ROOT = .*/PUBLIC_ROOT = '$public_root'/" \
    -e "s/^PUBLIC_ANCHOR = .*/PUBLIC_ANCHOR = '$base'/" \
    "$root/tools/privacy-check/check.py" > "$tmp/tools/privacy-check/check.py"
git -C "$work" config core.hooksPath "$tmp/.githooks"

cat > "$tmp/fixture-ssh" <<'SSH'
#!/bin/sh
exec git receive-pack "$FIXTURE_REMOTE"
SSH
chmod +x "$tmp/fixture-ssh"
unset GIT_SSH_COMMAND
export FIXTURE_REMOTE="$remote" GIT_SSH="$tmp/fixture-ssh" GIT_SSH_VARIANT=simple
git -C "$work" remote add fixture 'ssh://synthetic.invalid/fixture.git'
export OPENWIZ_PRIVACY_LITERALS="$tmp/literals"
literal='synthetic confidential sample for hook proof'
printf '%s\n' "$literal" > "$OPENWIZ_PRIVACY_LITERALS"

mkdir -p "$work/docs"
printf '%s\n' 'Synthetic clean change' > "$work/docs/change.txt"
git -C "$work" add docs/change.txt
git -C "$work" commit -qm 'Clean docs change'
clean="$(git -C "$work" rev-parse HEAD)"
git -C "$work" push fixture HEAD:refs/heads/topic ||
  fail 'a clean ref update must succeed without build dependencies'
[ "$(git -C "$remote" rev-parse refs/heads/topic)" = "$clean" ] ||
  fail 'the clean push did not update topic'
echo 'ok: clean ref update without build dependencies'

printf '%s\n' "$literal" > "$work/planted.txt"
git -C "$work" add planted.txt
git -C "$work" commit -qm 'Plant a synthetic private literal'
if git -C "$work" push fixture "$clean:refs/heads/keep" HEAD:refs/heads/topic > "$tmp/refusal" 2>&1; then
  fail 'a private literal must stop the whole push'
fi
grep -q '^T3 ' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected a private literal finding'; }
[ "$(git -C "$remote" rev-parse refs/heads/keep)" = "$base" ] ||
  fail 'the refused push changed keep'
[ "$(git -C "$remote" rev-parse refs/heads/topic)" = "$clean" ] ||
  fail 'the refused push changed topic'
echo 'ok: a private literal stops both ref updates'

OPENWIZ_PRIVACY_LITERALS="$tmp/missing" git -C "$work" push fixture :refs/heads/topic ||
  fail 'deleting a ref must succeed without scanning'
status=0
git -C "$remote" show-ref --verify --quiet refs/heads/topic || status=$?
[ "$status" -eq 1 ] || fail 'the remote topic ref was not deleted'
[ "$(git -C "$remote" rev-parse refs/heads/keep)" = "$base" ] ||
  fail 'the deletion changed keep'
echo 'ok: deletion removes only the named ref'

git -C "$work" reset --hard -q "$clean"
personal_email='robin''@''mail.invalid'
GIT_AUTHOR_EMAIL="$personal_email" git -C "$work" commit --allow-empty -qm 'Personal author email'
if git -C "$work" push fixture HEAD:refs/heads/keep > "$tmp/refusal" 2>&1; then
  fail 'a personal author email must stop the push'
fi
grep -q '^C3 commit-1-author:1$' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected C3 author refusal'; }
! grep -Fq "$personal_email" "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'refusal leaked author email'; }

git -C "$work" reset --hard -q "$clean"
GIT_COMMITTER_EMAIL="$personal_email" git -C "$work" commit --allow-empty -qm 'Personal committer email'
if git -C "$work" push fixture HEAD:refs/heads/keep > "$tmp/refusal" 2>&1; then
  fail 'a personal committer email must stop the push'
fi
grep -q '^C3 commit-1-committer:1$' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected C3 committer refusal'; }
! grep -Fq "$personal_email" "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'refusal leaked committer email'; }

git -C "$work" reset --hard -q "$clean"
GIT_AUTHOR_EMAIL='41898282+synthetic-bot[bot]@users.noreply.github.com' \
  GIT_COMMITTER_EMAIL='noreply@github.com' \
  git -C "$work" commit --allow-empty -qm 'Bot author with GitHub web-flow committer'
git -C "$work" push fixture HEAD:refs/heads/keep ||
  fail 'bot author with GitHub web-flow committer must pass'
echo 'ok: commit email checks enforce noreply, bot and web-flow committer rules'

bot_name='openwiz[bot]'
bot_email='356443998+openwiz[bot]@users.noreply.github.com'
bot_commit() {
  repo_dir="$1"
  shift
  GIT_AUTHOR_NAME="$bot_name" GIT_AUTHOR_EMAIL="$bot_email" \
    GIT_COMMITTER_NAME="$bot_name" GIT_COMMITTER_EMAIL="$bot_email" \
    git -C "$repo_dir" commit "$@"
}

git -C "$work" reset --hard -q "$clean"
if bot_commit "$work" --allow-empty -m '#5682: trailerless bot commit' > "$tmp/refusal" 2>&1; then
  fail 'openwiz[bot] non-merge commit without Built-by trailer must stop the commit'
fi
grep -q 'missing a Built-by: or Fixed-by:' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected missing-trailer refusal from commit-msg'; }
[ "$(git -C "$work" rev-parse HEAD)" = "$clean" ] ||
  fail 'refused trailerless openwiz[bot] commit still moved HEAD'

if bot_commit "$work" --allow-empty \
    -m '#5682: Built-by: claude-opus-5-5 in subject only' \
    -m 'Body paragraph without trailer block.' > "$tmp/refusal" 2>&1; then
  fail 'openwiz[bot] commit with Built-by only outside trailer block must stop the commit'
fi
grep -q 'missing a Built-by: or Fixed-by:' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected missing-trailer refusal for body-only Built-by'; }
[ "$(git -C "$work" rev-parse HEAD)" = "$clean" ] ||
  fail 'refused body-only Built-by commit still moved HEAD'

if WIZ_BUILT_BY='gemini-4-neon' bot_commit "$work" --allow-empty \
    -m '#5682: unrecognized trailer' \
    -m 'Built-by: unknown-bot' > "$tmp/refusal" 2>&1; then
  fail 'openwiz[bot] commit with unrecognized Built-by family must stop the commit'
fi
grep -q 'names no recognized model family' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected unrecognized-family refusal from commit-msg'; }
[ "$(git -C "$work" rev-parse HEAD)" = "$clean" ] ||
  fail 'refused unrecognized Built-by commit still moved HEAD'

if WIZ_BUILT_BY='unknown-bot' bot_commit "$work" --allow-empty \
    -m '#5682: unrecognized env model' > "$tmp/refusal" 2>&1; then
  fail 'unrecognized WIZ_BUILT_BY must not satisfy commit-msg'
fi
grep -q 'WIZ_BUILT_BY names no recognized model family' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected WIZ_BUILT_BY refusal from commit-msg'; }
if git -C "$work" config --local --get openwiz.builtBy >/dev/null 2>&1; then
  fail 'unrecognized WIZ_BUILT_BY must not be persisted to openwiz.builtBy'
fi

bad_multiline="$(printf 'gemini-4-neon\nCo-Authored-By: Bad <bad@users.noreply.github.com>')"
if WIZ_BUILT_BY="$bad_multiline" bot_commit "$work" --allow-empty \
    -m '#5682: multiline env model' > "$tmp/refusal" 2>&1; then
  fail 'multiline WIZ_BUILT_BY must be refused'
fi
grep -q 'WIZ_BUILT_BY names no recognized model family' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected multiline WIZ_BUILT_BY refusal'; }
if git -C "$work" config --local --get openwiz.builtBy >/dev/null 2>&1; then
  fail 'multiline WIZ_BUILT_BY must not be persisted to openwiz.builtBy'
fi

WIZ_BUILT_BY='gemini-4-neon' bot_commit "$work" --allow-empty -q -m '#5682: first shell commit' ||
  fail 'openwiz[bot] commit with valid WIZ_BUILT_BY must pass'
git -C "$work" log -1 --format=%B | grep -qx 'Built-by: gemini-4-neon' ||
  fail 'commit-msg did not stamp Built-by from WIZ_BUILT_BY'
[ "$(git -C "$work" config --local --get openwiz.builtBy)" = 'gemini-4-neon' ] ||
  fail 'commit-msg did not persist WIZ_BUILT_BY into local openwiz.builtBy'

env -u WIZ_BUILT_BY GIT_AUTHOR_NAME="$bot_name" GIT_AUTHOR_EMAIL="$bot_email" \
  GIT_COMMITTER_NAME="$bot_name" GIT_COMMITTER_EMAIL="$bot_email" \
  git -C "$work" commit --allow-empty -q -m '#5682: fresh shell commit' ||
  fail 'fresh shell openwiz[bot] commit must reuse persisted openwiz.builtBy'
git -C "$work" log -1 --format=%B | grep -qx 'Built-by: gemini-4-neon' ||
  fail 'fresh shell commit did not stamp Built-by from persisted openwiz.builtBy'

good_head="$(git -C "$work" rev-parse HEAD)"
printf '\377\376invalid utf8\n' > "$tmp/bad-utf8-msg"
if env -u WIZ_BUILT_BY GIT_AUTHOR_NAME="$bot_name" GIT_AUTHOR_EMAIL="$bot_email" \
    GIT_COMMITTER_NAME="$bot_name" GIT_COMMITTER_EMAIL="$bot_email" \
    git -C "$work" commit --allow-empty -F "$tmp/bad-utf8-msg" > "$tmp/refusal" 2>&1; then
  fail 'unreadable non-UTF-8 commit message must stop the commit'
fi
grep -q 'could not read commit message' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected failed-read refusal from commit-msg'; }
[ "$(git -C "$work" rev-parse HEAD)" = "$good_head" ] ||
  fail 'failed-read commit still moved HEAD'
[ "$(git -C "$work" config --local --get openwiz.builtBy)" = 'gemini-4-neon' ] ||
  fail 'failed-read commit lost existing openwiz.builtBy'
env -u WIZ_BUILT_BY GIT_AUTHOR_NAME="$bot_name" GIT_AUTHOR_EMAIL="$bot_email" \
  GIT_COMMITTER_NAME="$bot_name" GIT_COMMITTER_EMAIL="$bot_email" \
  git -C "$work" commit --allow-empty -q -m '#5682: safe retry after failed read' ||
  fail 'safe retry after failed read must succeed with preserved openwiz.builtBy'
git -C "$work" log -1 --format=%B | grep -qx 'Built-by: gemini-4-neon' ||
  fail 'safe retry did not reuse preserved openwiz.builtBy'

git -C "$work" config --local --unset openwiz.builtBy
bot_commit "$work" --allow-empty -q -m '#5682: explicit fixed-by' -m 'Fixed-by: OpenAI Codex sol-medium' ||
  fail 'openwiz[bot] commit with explicit Fixed-by trailer must pass'
if git -C "$work" log -1 --format=%B | grep -qi '^Built-by:'; then
  fail 'explicit Fixed-by trailer must not also stamp Built-by'
fi

global_work="$tmp/global-work"
git init -q -b main "$global_work"
git -C "$global_work" config core.hooksPath "$tmp/.githooks"
git config --global openwiz.builtBy 'claude-opus-5-5'
cat > "$tmp/commented-msg" <<'MSG'
#5682: subject starting with ticket hash

# Please enter the commit message for your changes.
# On branch main
MSG
env -u WIZ_BUILT_BY GIT_AUTHOR_NAME="$bot_name" GIT_AUTHOR_EMAIL="$bot_email" \
  GIT_COMMITTER_NAME="$bot_name" GIT_COMMITTER_EMAIL="$bot_email" \
  git -C "$global_work" commit --allow-empty -q -F "$tmp/commented-msg" ||
  fail 'fresh repo must reuse global openwiz.builtBy and preserve ticket-hash subject'
git -C "$global_work" log -1 --format=%B | grep -qx '#5682: subject starting with ticket hash' ||
  fail 'ticket-hash subject was altered'
git -C "$global_work" log -1 --format=%B | grep -qx 'Built-by: claude-opus-5-5' ||
  fail 'global openwiz.builtBy was not stamped into trailer block'
git config --global --unset openwiz.builtBy

git -C "$work" reset --hard -q "$clean"
git -C "$work" checkout -q -b bot-merge-side
bot_commit "$work" --allow-empty -q -m '#5682: side commit' -m 'Built-by: gemini-4-neon'
git -C "$work" checkout -q main
git -C "$work" commit --allow-empty -q -m 'Human commit without Built-by trailer' ||
  fail 'non-bot commit without Built-by must pass'
if git -C "$work" log -1 --format=%B | grep -qi '^Built-by:'; then
  fail 'non-bot commit must not be stamped with Built-by'
fi
GIT_AUTHOR_NAME="$bot_name" GIT_AUTHOR_EMAIL="$bot_email" \
  GIT_COMMITTER_NAME="$bot_name" GIT_COMMITTER_EMAIL="$bot_email" \
  git -C "$work" merge --no-ff --no-edit -q bot-merge-side ||
  fail 'openwiz[bot] merge commit without Built-by must pass'
bot_merge_head="$(git -C "$work" rev-parse HEAD)"

private_bot="$tmp/private-bot"
git init -q -b main "$private_bot"
git -C "$private_bot" config core.hooksPath "$tmp/.githooks"
git -C "$private_bot" remote add origin 'https://github.com/jparker2006/ClosedWiz.git'
bot_commit "$private_bot" --allow-empty -q -m 'Private repo bot commit without trailer' ||
  fail 'commit-msg must skip private ClosedWiz origin'

spoof_bot="$tmp/spoof-bot"
git init -q -b main "$spoof_bot"
git -C "$spoof_bot" config core.hooksPath "$tmp/.githooks"
git -C "$spoof_bot" remote add origin 'https://synthetic.invalid/user@github.com/jparker2006/ClosedWiz.git'
if bot_commit "$spoof_bot" --allow-empty -m 'Spoofed origin bot commit' > "$tmp/refusal" 2>&1; then
  fail 'spoofed ClosedWiz origin must not bypass commit-msg'
fi
grep -q 'missing a Built-by: or Fixed-by:' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected missing-trailer refusal on spoofed origin'; }
echo 'ok: commit-msg persists openwiz.builtBy across fresh shells and enforces openwiz[bot] trailers'

git -C "$work" push fixture "$bot_merge_head:refs/heads/bot-keep" ||
  fail 'pre-push must accept openwiz[bot] merge commit over valid parents'

git -C "$work" reset --hard -q "$bot_merge_head"
bot_commit "$work" --no-verify --allow-empty -q -m '#5682: bypassed trailerless bot commit'
if git -C "$work" push fixture HEAD:refs/heads/bot-keep > "$tmp/refusal" 2>&1; then
  fail 'pre-push must refuse outgoing openwiz[bot] non-merge commit without Built-by trailer'
fi
grep -q 'missing a Built-by: or Fixed-by:' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected missing-trailer refusal from pre-push'; }
[ "$(git -C "$remote" rev-parse refs/heads/bot-keep)" = "$bot_merge_head" ] ||
  fail 'refused trailerless openwiz[bot] push still updated bot-keep'

bot_commit "$work" --allow-empty -q -m '#5682: valid head over bad ancestor' -m 'Built-by: gemini-4-neon'
if git -C "$work" push fixture HEAD:refs/heads/bot-keep > "$tmp/refusal" 2>&1; then
  fail 'pre-push must refuse earlier unpushed trailerless openwiz[bot] commit under valid head'
fi
grep -q 'missing a Built-by: or Fixed-by:' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected missing-trailer refusal on ancestor commit'; }
if git -C "$work" push fixture HEAD:refs/heads/new-bot-branch > "$tmp/refusal" 2>&1; then
  fail 'pre-push must refuse new branch carrying trailerless openwiz[bot] commit'
fi
grep -q 'missing a Built-by: or Fixed-by:' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected missing-trailer refusal on new branch'; }
[ "$(git -C "$remote" rev-parse refs/heads/bot-keep)" = "$bot_merge_head" ] ||
  fail 'refused ancestor openwiz[bot] push still updated bot-keep'

git -C "$work" reset --hard -q "$bot_merge_head"
bot_commit "$work" --no-verify --allow-empty -q -m '#5682: bad family' -m 'Built-by: unknown-bot'
if git -C "$work" push fixture HEAD:refs/heads/bot-keep > "$tmp/refusal" 2>&1; then
  fail 'pre-push must refuse openwiz[bot] commit with unrecognized Built-by family'
fi
grep -q 'names no recognized model family' "$tmp/refusal" || { cat "$tmp/refusal" >&2; fail 'expected unrecognized-family refusal from pre-push'; }

git -C "$work" reset --hard -q "$bot_merge_head"
bot_commit "$work" --allow-empty -q -m '#5682: valid built-by push' -m 'Built-by: gemini-4-neon'
bot_commit "$work" --allow-empty -q -m '#5682: valid fixed-by push' -m 'Fixed-by: OpenAI Codex sol-medium'
good_bot="$(git -C "$work" rev-parse HEAD)"
git -C "$work" push fixture HEAD:refs/heads/bot-keep ||
  fail 'pre-push must accept openwiz[bot] commits with valid Built-by and Fixed-by trailers'
[ "$(git -C "$remote" rev-parse refs/heads/bot-keep)" = "$good_bot" ] ||
  fail 'valid openwiz[bot] push did not update bot-keep'

git -C "$work" reset --hard -q "$clean"
bot_commit "$work" --no-verify --allow-empty -q -m '#5682: historical main bot commit without trailer'
old_main_bot="$(git -C "$work" rev-parse HEAD)"
git -C "$remote" fetch -q "$work" "$old_main_bot:refs/heads/main"
git -C "$work" update-ref refs/remotes/fixture/main "$old_main_bot"

git -C "$work" reset --hard -q "$clean"
bot_commit "$work" --no-verify --allow-empty -q -m '#5682: historical side bot commit without trailer'
old_side_bot="$(git -C "$work" rev-parse HEAD)"
git -C "$remote" fetch -q "$work" "$old_side_bot:refs/heads/other-published"
git -C "$work" update-ref refs/remotes/fixture/other-published "$old_side_bot"

git -C "$work" reset --hard -q "$clean"
bot_commit "$work" --allow-empty -q -m '#5682: older branch commit before main bot commit' -m 'Built-by: gemini-4-neon'
old_branch_base="$(git -C "$work" rev-parse HEAD)"
git -C "$work" push fixture "$old_branch_base:refs/heads/bot-old" ||
  fail 'initial push of older branch with valid Built-by must pass'

GIT_AUTHOR_NAME="$bot_name" GIT_AUTHOR_EMAIL="$bot_email" \
  GIT_COMMITTER_NAME="$bot_name" GIT_COMMITTER_EMAIL="$bot_email" \
  git -C "$work" merge --no-ff --no-edit -q refs/remotes/fixture/main ||
  fail 'merging published main into older branch failed'
merged_main_head="$(git -C "$work" rev-parse HEAD)"
git -C "$work" push fixture "$merged_main_head:refs/heads/bot-old" ||
  fail 'pre-push must exclude already-published main commits when pushing an existing branch after merging main'
[ "$(git -C "$remote" rev-parse refs/heads/bot-old)" = "$merged_main_head" ] ||
  fail 'push after merging published main did not update bot-old'

GIT_AUTHOR_NAME="$bot_name" GIT_AUTHOR_EMAIL="$bot_email" \
  GIT_COMMITTER_NAME="$bot_name" GIT_COMMITTER_EMAIL="$bot_email" \
  git -C "$work" merge --no-ff --no-edit -q refs/remotes/fixture/other-published ||
  fail 'merging another published remote branch failed'
merged_side_head="$(git -C "$work" rev-parse HEAD)"
git -C "$work" push fixture "$merged_side_head:refs/heads/bot-old" ||
  fail 'pre-push must exclude commits already published on another destination branch'
[ "$(git -C "$remote" rev-parse refs/heads/bot-old)" = "$merged_side_head" ] ||
  fail 'push after merging another published branch did not update bot-old'

bot_commit "$work" --no-verify --allow-empty -q -m '#5682: new trailerless bot commit after merge'
new_bad_bot="$(git -C "$work" rev-parse HEAD)"
if git -C "$work" push fixture HEAD:refs/heads/bot-old > "$tmp/refusal" 2>&1; then
  fail 'pre-push must still refuse a new trailerless openwiz[bot] commit added after merging published main'
fi
grep -q "commit $(printf '%s' "$new_bad_bot" | cut -c1-12) is missing a Built-by: or Fixed-by:" "$tmp/refusal" || {
  cat "$tmp/refusal" >&2
  fail 'expected refusal naming the new trailerless commit after merge'
}
[ "$(git -C "$remote" rev-parse refs/heads/bot-old)" = "$merged_side_head" ] ||
  fail 'refused post-merge push still updated bot-old'

git -C "$work" remote add other 'ssh://synthetic.invalid/other.git'
git -C "$work" update-ref refs/remotes/other/leak "$new_bad_bot"
if git -C "$work" push fixture HEAD:refs/heads/new-from-other > "$tmp/refusal" 2>&1; then
  fail 'pre-push must not let an unrelated remote tracking ref hide an unpushed trailerless commit on a new branch'
fi
grep -q "commit $(printf '%s' "$new_bad_bot" | cut -c1-12) is missing a Built-by: or Fixed-by:" "$tmp/refusal" || {
  cat "$tmp/refusal" >&2
  fail 'expected refusal when only an unrelated remote holds the trailerless commit'
}
git -C "$work" remote remove other

echo 'ok: pre-push enforces Built-by/Fixed-by model-family trailers on outgoing openwiz[bot] non-merge commits'
