"""A window that can be dismissed without aiming at the close button.

Both of the app's own windows — settings and the tour — are things you open,
use and are done with. They should go away as readily as they came up, so
both answer Esc and ⌘W. The app runs without a main menu (there is no Dock
icon to hang one from by default), so no Close item carries ⌘W for us; the
window has to catch it by hand.

Dismissing goes through `performClose_` rather than `orderOut_` so that a
delegate's `windowWillClose:` still runs — the tour stops its demo there.
"""

import objc
from AppKit import NSEventModifierFlagCommand, NSWindow


class DismissableWindow(NSWindow):
    def cancelOperation_(self, sender):
        """Esc. AppKit routes it here once nothing else claims it."""
        self.performClose_(None)

    def performKeyEquivalent_(self, event):
        if (event.modifierFlags() & NSEventModifierFlagCommand
                and event.charactersIgnoringModifiers() == "w"):
            self.performClose_(None)
            return True
        return objc.super(DismissableWindow, self).performKeyEquivalent_(event)
