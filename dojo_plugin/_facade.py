"""Runtime module proxy keeping facade monkeypatches synchronized with submodules."""

import sys
import types


def install_facade_proxy(module_name: str, submodules: tuple):
    """Upgrade *module_name* in-place so attribute writes propagate to submodules."""

    module = sys.modules[module_name]
    resolved = tuple(sub for sub in submodules if sub is not None)

    class _FacadeModule(types.ModuleType):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            for submodule in resolved:
                if name in submodule.__dict__:
                    setattr(submodule, name, value)

        def __delattr__(self, name):
            super().__delattr__(name)
            for submodule in resolved:
                if name in submodule.__dict__:
                    delattr(submodule, name)

    _FacadeModule.__name__ = f"{module.__name__}._FacadeModule"
    module.__class__ = _FacadeModule
    return module
