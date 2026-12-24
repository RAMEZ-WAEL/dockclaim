"""Server-side write guards shared by the claim models.

Hidden buttons are not access control: any internal user can call ``create`` and ``write`` over RPC. The claim models
therefore accept only an explicit list of fields from callers, so a field added later is protected by default.
"""

from odoo import _
from odoo.exceptions import AccessError

# Chatter and activity mixins write these through the public write() method.
MIXIN_PREFIXES = ("message_", "activity_", "website_message_")


def check_fields(model, vals, allowed):
    """Raise when ``vals`` contains a field that callers may not set themselves."""
    forbidden = sorted(name for name in vals if name not in allowed and not name.startswith(MIXIN_PREFIXES))
    if forbidden:
        raise AccessError(
            _(
                "%(model)s: %(fields)s can only be changed by the claim workflow.",
                model=model._description,
                fields=", ".join(forbidden),
            )
        )


def without_forged_defaults(model, allowed):
    """Drop ``default_<field>`` context keys for protected fields.

    The context comes from the client. Without this, ``default_workflow_state='approved'`` would bypass a check that
    only looks at ``vals``.
    """
    context = {
        key: value
        for key, value in model.env.context.items()
        if not key.startswith("default_") or key.removeprefix("default_") in allowed
    }
    return model.with_context(context) if len(context) != len(model.env.context) else model
