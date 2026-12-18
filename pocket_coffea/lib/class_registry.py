"""Registration of weight and calibrator classes by name.

The metaclasses of ``WeightWrapper`` and ``Calibrator`` keep every class that
declares a ``name`` in a process-wide dictionary. A name may be registered only
once, so that two different classes cannot claim the same weight or calibrator.

Loading the same file again (a configuration loaded twice in one process, a
module executed under another name) defines the same classes again. Those are
recognised by where they are defined: the same qualified name, file and line.
They replace the earlier entry instead of raising.
"""
import os
import sys

_SITE_ATTRIBUTE = "_pocket_coffea_definition_site"


def _definition_site(cls, skip_files):
    """Return (qualified name, file, line) of the code that defined ``cls``.

    The frames of the registration machinery itself (``skip_files``, such as
    the metaclass and ``WeightLambda.wrap_func``) are skipped, so that the site
    is the ``class`` statement or the call of ``wrap_func`` in the user's file.
    """
    skip = {os.path.abspath(f) for f in skip_files}
    skip.add(os.path.abspath(__file__))
    frame = sys._getframe(1)
    while frame is not None:
        filename = frame.f_code.co_filename
        if os.path.abspath(filename) not in skip:
            return (cls.__qualname__, os.path.abspath(filename), frame.f_lineno)
        frame = frame.f_back
    return None


def register_class(registry, name, cls, kind, skip_files):
    """Register ``cls`` under ``name`` in ``registry``.

    A name already registered by a class defined at the same place (the same
    file loaded again) is replaced by the new class. Any other class raises
    ``ValueError``.
    """
    site = _definition_site(cls, skip_files)
    setattr(cls, _SITE_ATTRIBUTE, site)
    if name in registry:
        previous_site = getattr(registry[name], _SITE_ATTRIBUTE, None)
        if site is None or site != previous_site:
            raise ValueError(
                f"{kind} with name {name} already registered. Please use a different name."
            )
    registry[name] = cls
