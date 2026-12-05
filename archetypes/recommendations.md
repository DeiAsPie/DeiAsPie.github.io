---
title: "{{ replace .Name "-" " " | title }}"
date: {{ .Date }}
draft: false
# categories: []     # optional
# tags: []           # optional
# link: ""           # optional (external URL)
# image: ""          # optional, auto-detects first bundle image if omitted
# summary: ""        # optional, falls back to .Summary if omitted
# lastReviewed: ""   # optional. This is the key. Any letter case is read. It wins if both keys exist. An invalid value is a lint error.
---

Write your recommendation here. Explain why you recommend it, key features, and who it’s for.

Authoring tips:

- Prefer page bundles: put an image in the same folder; it will be auto-detected.
- If no summary is set, the first sentence of the content will be used.
