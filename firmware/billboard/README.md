# Billboard firmware (not written yet)

Blocked on the exact display module and controller, which are still open decisions.
Nothing in this directory has been compiled or run on hardware.

Computer 2 already speaks the following **proposed** line protocol over USB serial
(`apps/distribution/distribution/billboard.py`), exercised only against a mock transport:

```
host -> controller   !S|<ref>|<ttl_seconds>|<text>\n    show warning for ttl seconds
host -> controller   !C|<ref>\n                          clear and restore normal content
controller -> host   !A|<ref>\n                          acknowledge the frame
```

* Text is printable ASCII only (0x20-0x7E); other characters are sent as `?`.
* Escapes inside text: `\\` for backslash, `\p` for `|`, `\x` for `!`.
* Default maximum text length is 120 characters; longer text is shortened and the
  dashboard preview says so.
* `ttl_seconds` is a remaining lifetime, so the controller needs no real-time clock.
  The firmware must clear itself when it runs out, even if the host disappears.
* On start-up the host sends `!C|startup`.

Once the module is chosen, confirm: character set and scrolling, serial speed, power,
and whether an acknowledgement can be sent after the display has actually been updated.
