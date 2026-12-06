#!/bin/sh
# Open a GitHub issue that mentions and is assigned to the repository owner, unless one with this title is open.
# Needs GH_TOKEN with issues:write. This repository is public: put no instance details in the text.
set -eu
title=$1
body=$2
open=$(gh issue list --state open --limit 100 --json title --jq '.[].title')
if printf '%s\n' "$open" | grep -qxF "$title"; then
    echo "Issue already open: $title"
    exit 0
fi
gh issue create --title "$title" --assignee "$GITHUB_REPOSITORY_OWNER" --body "@$GITHUB_REPOSITORY_OWNER $body
Run: $GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID"
