"""A second plugin, only for tests/calibre_check.py: uses the real one as a person would."""
from calibre.customize import InterfaceActionBase


class Driver(InterfaceActionBase):
    name = 'NickelDrop test driver'
    supported_platforms = ['windows', 'osx', 'linux']
    version = (1, 0, 0)
    minimum_calibre_version = (8, 0, 0)
    actual_plugin = 'calibre_plugins.nickeldrop_driver.action:DriverAction'
