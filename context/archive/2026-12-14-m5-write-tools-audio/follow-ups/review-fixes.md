# Review follow-ups

Observations from `reviews/impl-review.md`, left for later.

- [ ] F5: mark `record_audio` destructive; do not replace anything but an `el_` reference
- [ ] F6: build the duplicate comparison pool once per `add_cards` call
- [ ] F7: leave notes without audio text out of the default recording selection; put failing ones last
- [ ] F8: always HTML-escape cloze text
- [ ] F9: cap the length of a recorded text; remove a file whose write failed
- [ ] F10: tests for the `timeout` media outcome, an unreadable media database, the filtered-deck refusal, the file name returned by `write_data` and the `media_sync` command
