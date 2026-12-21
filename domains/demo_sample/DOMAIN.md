---
domain_id: demo_sample
display_name: "Demo Sample Pack (Pure Markdown)"
category: demo_mcq
grading_mode: mcq
export:
  render_mode: markdown
source_sort:
  strategy: auto
facets:
  - key: difficulty
    label: Difficulty
    placement: primary
    sort:
      strategy: explicit
      order: ["easy", "medium", "hard"]
  - key: subject
    label: Subject
    placement: more
    sort:
      strategy: natural_asc
controls:
  show_question_number: true
  default_time_limit_min: 10
presets:
  - id: quick_demo
    label: "3Q · 10m"
    count: 3
    time_limit_min: 10
    random: false
---

# Demo Sample Pack

A minimal, original 3-question pure-Markdown question bank bundled with PaperReckoner so fresh clones boot into a working interface immediately.

All questions in this pack are original examples authored specifically for PaperReckoner and contain no copyrighted third-party examination content.
