"""NickelDrop for calibre: sends books to a Kobo over Wi-Fi. No GUI imports here: calibre loads this
file in its command-line programs too."""
from calibre.customize import InterfaceActionBase


class NickelDropPlugin(InterfaceActionBase):
    name = 'NickelDrop'
    description = 'Send books to a Kobo over Wi-Fi, with NickelDrop'
    supported_platforms = ['windows', 'osx', 'linux']
    author = 'blobcatz'
    version = (0, 1, 0)  # VERSION in client.py too
    minimum_calibre_version = (8, 0, 0)
    actual_plugin = 'calibre_plugins.nickeldrop.action:NickelDropAction'

    def is_customizable(self):
        return True

    def config_widget(self):
        from calibre_plugins.nickeldrop.config import ConfigWidget
        return ConfigWidget(self.actual_plugin_)

    def save_settings(self, config_widget):
        config_widget.save()
