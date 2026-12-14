# Review follow-ups

Observations from `reviews/impl-review.md`, left for later.

- [x] F5: mark `record_audio` destructive; do not replace anything but an `el_` reference (done in `m5-review-fixes`)
- [x] F6: build the duplicate comparison pool once per `add_cards` call (done in `m5-followups-f6-f10`)
- [x] F7: leave notes without audio text out of the default recording selection; put failing ones last (done in `m5-review-fixes`)
- [x] F8: always HTML-escape cloze text (done in `m5-review-fixes`)
- [x] F9: cap the length of a recorded text; remove a file whose write failed (done in `m5-review-fixes`)
- [x] F10: tests for the `timeout` media outcome, an unreadable media database, the filtered-deck refusal, the file name returned by `write_data` and the `media_sync` command (done in `m5-followups-f6-f10`)
