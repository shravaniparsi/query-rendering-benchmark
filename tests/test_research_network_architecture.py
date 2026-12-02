import io
import unittest
from unittest.mock import patch

from scripts.research_network import client_distribution, install_client


class ResearchNetworkArchitecture(unittest.TestCase):
    def test_architectures_have_distinct_official_pins(self):
        self.assertEqual(client_distribution('X64'), (
            'amd64', '624ea093d47d62cf56f17b8332d74b8decda4a1faa610ebc60a1de334b2b3dc9'))
        self.assertEqual(client_distribution('ARM64'), (
            'arm64', 'a1c249ce6bdebef62e1ae3b997595555bce2ae4709bf95a718e9ca7a129dad7e'))
        for architecture in ('ARM', 'X86', 'AMD64', 'arm64', '', None):
            with self.subTest(architecture=architecture), self.assertRaises(ValueError):
                client_distribution(architecture)

    def test_install_selects_architecture_and_rejects_unverified_bytes(self):
        for runner_arch, archive_arch in (('X64', 'amd64'), ('ARM64', 'arm64')):
            with self.subTest(architecture=runner_arch), \
                    patch.dict('os.environ', {'RUNNER_ARCH': runner_arch}), \
                    patch('scripts.research_network.urlopen', return_value=io.BytesIO(b'unverified archive')) as download, \
                    patch('scripts.research_network.subprocess.run') as install:
                with self.assertRaisesRegex(ValueError, 'checksum differs'):
                    install_client()
                download.assert_called_once_with(
                    f'https://pkgs.tailscale.com/stable/tailscale_1.104.4_{archive_arch}.tgz', timeout=60)
                install.assert_not_called()
        with patch.dict('os.environ', {'RUNNER_ARCH': 'ARM'}), \
                patch('scripts.research_network.urlopen') as download:
            with self.assertRaisesRegex(ValueError, 'architecture required'):
                install_client()
            download.assert_not_called()


if __name__ == '__main__':
    unittest.main()
