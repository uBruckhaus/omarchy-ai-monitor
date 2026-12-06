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
