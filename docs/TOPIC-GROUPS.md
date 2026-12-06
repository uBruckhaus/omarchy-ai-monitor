# Task 07 — Topic groups and group reports (shared contract)

Status: **Spec** (2026-12-06, Claude). Built in both apps that share the history:
Maprisma AI Monitor (Dart/Flutter, this repo) and the Omarchy AI Monitor plugin
(Python/QML, `omarchy-ai-monitor`). This file is copied there as
`docs/TOPIC-GROUPS.md`; both copies must stay identical.

Uwe's request: "in history of maprisma ai monitor can we create topic groupings, for
example vibe coding, mail tasks, imaging, pc setups etc, let the user manage this
grouping … extended reporting", "apply the features also to omarchy ai monitor".
Web research (Claude subagent + agy, 2026-12-06): ActivityWatch categories with
rules, Timing (manual beats rules, drag → rule, re-apply), RescueTime "sort
uncategorized", Toggl/Clockify, Rize (AI suggestions confirmed by the user),
Anthropic Clio / OpenAI usage taxonomies. Result: two levels (group → topic), an
always visible Uncategorised bucket, assignment manual > rules > AI suggestion.

## 1. Model

* A **group** gathers topics. The topic an agent sends stays as it is (leaf level).
* The group of a work item is **computed when it is read**, from its topic (and
  title/agent for rules). Nothing is written into `works`; no schema change
  (`user_version` stays 3). Renaming a group, moving a topic or editing a rule
  changes past history at once.
* An item whose topic matches nothing is in **Uncategorised** (group id
  `uncategorised`, never stored, always shown, can't be deleted or renamed; its
  display name is translated).

## 2. Storage: shared `~/.config/ai-monitor/config.json`

New top-level key `topic_groups` (both writers already keep unknown keys; write
under the same lock/atomic write as the other keys):

```json
"topic_groups": {
  "version": 1,
  "groups": [
    {"id": "coding", "name": "", "color": "#4dd6c8", "icon": "code",
     "topics": ["maprisma settings", "website"],
     "rules": [{"field": "topic", "match": "contains", "text": "maprisma"}]}
  ]
}
```

* Key absent → the **default groups** (§5) are in effect with no topics and the
  default rules (§5). The key is written only when the user changes something;
  "Reset to default" removes it.
* `groups`: ordered list, at most 32. Order = display order **and** rule priority.
* `id`: `^[a-z0-9][a-z0-9-]{0,31}$`, unique; `uncategorised` is reserved. New user
  groups get `g-<8 hex>`.
* `name`: cleaned (control chars removed, whitespace folded), at most 40 chars.
  `""` on a default id means "show the translated default name"; on a user group
  it falls back to the id.
* `color`: `#rrggbb` or `""` (default colour of the id, else a palette colour by
  position). `icon`: one of the names in §5's icon list, or `""` (folder).
* `topics`: topic **keys** (`topicKey()` / `store.topic_key()`), unique across all
  groups (a key in two groups: the first group wins and a writer drops the later
  copy), at most 500 per group.
* `rules`: at most 20 per group, each `{field, match, text}`:
  * `field` ∈ `topic` | `title` | `agent`
  * `match` ∈ `contains` | `is` | `regex`
  * `text`: 1–80 chars. `contains`/`is` compare **casefolded, spaces folded**
    (the same folding as `topicKey`, without the cap/redaction) — for `topic`
    against the topic key, for `title`/`agent` against the folded value.
    `regex`: case-insensitive, matched with search semantics; an invalid regex or
    one longer than 80 chars never matches (and the UI refuses to save it). Use
    only syntax common to Dart `RegExp` and Python `re`.
* Invalid entries are dropped on read (never fatal); an invalid top-level value
  means "defaults".

## 3. Assignment (identical in Dart and Python)

`groupOf(item)`, in this order:

1. **Pinned topic:** the first group (in order) whose `topics` contains the item's
   topic key.
2. **Rules:** groups in order, rules in order: the first rule that matches.
3. Otherwise `uncategorised`.

AI suggestions (step 6) never assign anything by themselves: an accepted
suggestion is written as a pinned topic.

## 4. Reports and filters

* Store/report API: new filter `group` (a group id, `uncategorised` allowed) for
  list/history/report, and new `group_by` value **`group`** beside
  day|topic|agent. Group rows carry `id`, `name` (display), `color`, `icon`,
  `works`, `seconds`, `tokens` (in+out), `cost_usd`, `share` (of seconds), and
  `topics` (top 10 topic rows inside the group: topic, works, seconds, cost).
* Grouping by topic for reports uses the topic **key** for grouping (display =
  the most recent spelling), so "Website"/"website" are one row.
* Stats additionally report, for the chosen period: `by_group`, `group_weekly`
  (ISO weeks, seconds per group), `group_agent` (seconds and cost per group ×
  agent), and `group_trend` (this period vs the previous period of the same
  length, seconds per group, delta).
* Export: Markdown gets a "By group" section; new **CSV** export (one row per work
  item: started_at, ended_at, title, topic, group, agent, model, active_seconds,
  input_tokens, output_tokens, cost_usd, outcome), RFC 4180 quoting, UTF-8.
  Values starting with `=`, `+`, `-`, `@` are prefixed with `'` (spreadsheet
  formula injection).
* MCP (both servers, same change, same version bump): `work_list` / `work_report`
  accept `group` and `group_by: "group"` (still behind `agents_read_history`). No
  new parameter on the write tools.

## 5. Defaults

| id | default name (en) | colour | icon | default rules (topic contains) |
|---|---|---|---|---|
| `coding` | Vibe coding | `#4dd6c8` | `code` | code, app, plugin, website, maprisma, script, bug |
| `mail` | Mail & Office | `#f5a97f` | `mail` | mail, email, office, calendar, invoice |
| `media` | Images & Media | `#c6a0f6` | `image` | image, photo, picture, video, audio, design |
| `system` | PC setup & System | `#8aadf4` | `computer` | setup, linux, system, desktop, driver, install, omarchy, kde, cosmic, hyprland |
| `writing` | Writing | `#eed49f` | `edit` | writing, text, letter, docs, translation |
| `research` | Research & Learning | `#a6da95` | `school` | research, learn, compare, study |
| `home` | Smart home | `#f0c6c6` | `home` | home assistant, smart home, lights, hue |
| `personal` | Planning & Personal | `#ee99a0` | `event` | plan, trip, holiday, recipe, shopping |
| `uncategorised` | Uncategorised | `#6e738d` | `help` | — (not in the list) |

Icon names (shared, mapped to each toolkit's own symbol): `code, mail, image,
computer, edit, school, home, event, folder, help, chart, music, game, work, star,
build`.

## 6. UI (both apps, each in its own style)

1. **Settings › Topic groups** (next to Topics): list of groups (colour dot,
   symbol, name, count of topics), add / rename / colour / symbol / move up-down /
   delete (its topics become Uncategorised; confirm), per group its pinned topics
   (remove) and rules (add/edit/remove, regex validated), and a **"Reset to
   default grouping"** button (Uwe asked for it explicitly): a confirmation that
   says what happens (own groups, colours, pinned topics and rules removed; the
   default groups and rules come back), then `topic_groups` is removed from
   config.json (other keys kept), a confirmation toast, History/Stats regroup at
   once.
   The Topics rows get a group picker.
2. **History:** a group filter beside topic/agent; each card's topic chip shows the
   group colour; clicking it offers "Put into group…" with an "always (pin the
   topic)" meaning; an "N topics uncategorised — Sort now" banner opens a list of
   the uncategorised topics (count, time) with a group picker per topic.
3. **Stats** (Uwe: "also in stats"): a **group filter** like History's (all
   KPIs, charts and lists then show only that group); the daily stacked chart can
   be coloured **by agent or by group** (toggle, remembered); new cards "By group"
   (bar + share, expandable to top topics), "Groups by week" (stacked bars),
   "This period vs last" (delta per group), "Group × agent" table; the existing
   "By topic" list shows each topic's group colour and is grouped by topic key.
4. **Export:** Markdown with "By group"; CSV (same filters as the view).
5. **AI suggestions (step 6):** "Suggest with AI" in the sort list: sends only
   topic strings and the group names to the shared AI helper (Maprisma: the
   helper configured in `~/.config/maprisma-ai/settings.json`; Omarchy: the same
   helper if present, else the button is hidden); the user accepts or rejects each
   suggestion.

All new strings in en, de, fr, es, it, pt, nl, pl.

## 7. Tests (both sides)

Shared fixture `topic_groups_cases.json` (in both repos, identical): config
values → expected cleaned config, and items `{topic, title, agent}` → expected
group id. Both test suites run it, so Dart and Python assign identically.

## 8. Round 2 decisions (2026-12-06, after cross-review; these override §2–§6 where they differ)

1. **Locked config writes.** Every write of `config.json` (any key, not only
   `topic_groups`) takes an exclusive `flock` on `~/.config/ai-monitor/config.json.lock`
   (created 0600, must be a regular file owned by the user, never followed through
   a symlink) around read → change → atomic replace. Readers don't lock.
2. **Size.** A write whose encoded JSON is over 64 KiB is refused with an error
   ("Too many topic groups, topics or rules"); nothing is written. At most 1000
   pinned topics in all groups together (500 per group still).
3. **Unknown `version`.** Missing, or the JSON number `1` / `1.0`: normal (`true` is not 1). Any other value: the groups are
   still read and used as far as they clean, but every change to `topic_groups` is
   refused ("made by a newer version"), except Reset (which the user confirms).
4. **List limits on read:** the first 32 raw entries of `groups` (invalid ones count), the first 20 rules of a group and
   the first 500 topics of a group are read; the rest is ignored.
5. **Rule text.** `contains`/`is`: control chars → space, spaces folded, trimmed;
   stored cleaned; 1–80 chars after cleaning. `regex`: stored exactly as typed
   (no trim); refused if it has control chars, is empty or longer than 80.
6. **Regex syntax (shared subset)** — both validators refuse anything else, so a rule
   saved by one app works the same in the other:
   literals; `.` `^` `$` `|`; groups `( … )` and `(?: … )`; classes `[ … ]`, `[^ … ]`
   with ranges; quantifiers `*` `+` `?` `{n}` `{n,}` `{n,m}` (n,m ≤ 100), each
   optionally lazy `?`; escapes `\d \s \D \S` and `\` before one of
   `. \ ( ) [ ] { } * + ? | ^ $ /`. Not allowed: `\w \W \b \B`, other escapes,
   `(?` forms other than `(?:`, possessive quantifiers, POSIX classes, and a
   quantifier on a group that itself contains a quantifier (`(a+)+`), to avoid
   runaway matching. Valid patterns are compiled case-insensitive (Dart
   `unicode: true`). Shared fixture: `regex_syntax` list of `{pattern, ok}`.
7. **Regex subject** = the same folded value `contains`/`is` use: the topic key for
   `topic`, the casefolded + space-folded text for `title`/`agent`, cut to 200 chars.
8. **Group names:** cleaned like stored text (control chars, secret redaction), at
   most 40 chars, a cut name ends in "…" (Dart's current behaviour).
9. **Colour/icon:** exact values only (no trimming); anything else becomes `""`.
   Writing the defaults (first change while the key is absent) writes `""` colour
   and icon.
10. **topicKey** must be identical in both apps; Python's `store.topic_key()` is the
    reference (e.g. "İstanbul" → Python's result). Fixture covers it.
11. **Report rows** (`group_by: "group"`): `key` = group id; `tokens` = in+out, `0`
    when none; sorted by seconds (desc), then group position. Top topics inside:
    `{topic, topic_key, works, seconds, cost_usd}`, sorted by seconds (desc), then
    `topic_key`. A topic row's `group` = the group of the topic's latest work.
12. **Export:** CSV and Markdown both follow the view's filters (range, topic,
    agent, group); Help/README say so. CSV: all rows of the range (cap 50000),
    oldest first; cost as a plain decimal (no exponent, trailing zeros removed, at
    most 6 decimals); newlines kept inside quoted cells; `outcome` empty for open
    works; `group` column = the shown (translated) name.
13. **MCP `group`:** string ≤ 32 chars, not case-changed; empty = no filter; an
    unknown id is a tool error.
14. **Sort now** lists the uncategorised topics of all time (not only the range).
15. **UI:** Esc first cancels an open confirmation (Reset, delete) or editor, then
    leaves the section; any change of `topic_groups` (also by the other app) regroups
    the view; edit-then-delete of a rule must not leave a stale editor.
16. **Speed:** the matcher is built once per config content (cache), not per item;
    stats series are computed in one pass.

## 9. Round 3 decisions (2026-12-06, after the second cross-review; override §8 where they differ)

1. **No runaway regexes (adds to §8.6).** Besides nested quantifiers, refuse:
   a quantified group that contains `|` (`(a|aa)*`), and more than **one**
   unbounded quantifier (`*`, `+`, `{n,}`) in the whole pattern (`.*.*x`).
   Numbers inside `{ }` are 1–3 digits (`a{0005}` refused), each ≤ 100.
2. **One control-character set** for rule text (§8.5) and the rule-text folding of
   `contains`/`is`: U+0000–U+001F, U+007F–U+009F, U+200B, U+200E, U+200F,
   U+2028, U+2029, U+202A–U+202E, U+2060, U+2066–U+2069, U+FEFF, U+FFF9–U+FFFB
   and lone surrogates. `contains`/`is`: each such char → space before folding;
   `regex`: refused if it has one. Length is counted in code points (emoji = 1).
   The same set → space also applies when folding item values (topic key aside,
   `title`/`agent`) before matching.
3. **CSV cells** are the stored values as they are (only the formula guard and
   RFC 4180 quoting); topic/group report rows use the stored topic as it is.
4. **Editors and outside changes (adds to §8.15):** when `topic_groups` changes
   from outside (the other app), open group/rule editors close; a rule update
   also carries the rule's old `{field, match, text}` and is refused if the rule
   at that index no longer matches it.
5. **"Customised" state** comes from the current config only (no sticky fallback).

## 10. Stats "all": This period vs last (Uwe, 2026-12-06)

For the range "all", `group_trend` is no longer empty: it compares the **last 30
days** (today and the 29 days before, local time, same day boundaries as the 30-day
range) with the **30 days before that**. Same fields `{group, seconds,
previous_seconds, delta_seconds}` and sorting as for the other ranges, and the
group filter applies. The card title adds the window, e.g. "This period vs last
(last 30 days)", replacing the old "not for all" note. Markdown export and MCP
`work_report` change only where they already show a trend today (no new sections).
New strings in all 8 languages.

## 11. Regex safety, final rule (2026-12-06, replaces the quantifier parts of §8.6 and §9.1)

Two reviews still found freezing patterns (`.?`×26`!` 70 s, `a{0,100}`×4`b`,
`((a|aa))+b`). The subset therefore gets one simple rule that bounds the work to
about n² steps on the 200-character subject:

1. A quantifier may only follow a **single atom**: a literal character, an escape
   (`\d`, `\s`, `\.` …), a class `[...]` or `.`. A quantifier after a group
   `( … )` / `(?: … )` is refused (`(?:ab)+`, `((a|aa))+b`).
2. The whole pattern has **at most one variable quantifier**, i.e. one of `?`, `*`,
   `+`, `{n,}` or `{n,m}` with n < m (a lazy `?` after it is part of the same
   quantifier). Fixed counts `{n}` don't count. `^v\d{1,3}\.\d+` and `.?.?x` are
   refused; `^v\d+`, `photo|image`, `(gimp|krita) .*` are fine.
3. Numbers in braces stay 1–3 digits, each ≤ 100, n ≤ m.
4. Error text (8 languages): "Too complex: use at most one ?, *, + or {n,m}, and
   only after a single character or class."
5. **At most one group that contains `|`** (a `|` at the top level, outside any
   group, stays fine): `(a|b)(c|d)` is refused, `(gimp|krita) .*` is fine.
6. **All brace numbers together ≤ 100** (each `{n}` counts n, each `{n,m}` counts
   m): `.{100}.{100}` and `\d{60}\d{60}` are refused, `\d{4}-\d{2}` is fine.
   Both use the §11.4 "Too complex" error text.
7. **Branch budget:** k × (brace total + 1) ≤ 200, where k = (number of top-level
   alternatives) × (number of alternatives in the one `|` group), each 1 when
   absent, and brace total as in §11.6. `(?:a|a).*.{99}!` is fine (2 × 100),
   `(?:a|b|c).*.{99}!` and `(?:a|…32×).*.{50}!` are refused ("Too complex").
