"""Parts of AeroTizen's command-line tool (https://github.com/helalaou/AeroTizen), MIT licensed.

Copied from commit b5e81b8f79c9e0ebb8a5d6d0d66ff9eb1aae6595 (cli/src/aerotizen/):
  sdb.py      pure-Python client for the TV's developer connection      (unchanged)
  signer.py   signs a .wgt the way the TV expects                         (unchanged)
  catalog.py  reads the TV's app list                                     (unchanged)
  sdk.py      runs a small helper on the TV as the SDK user               (one import changed)
  certs.py    Samsung sign-in and signing certificates                    (errors raise CertError;
              sign-in can be cancelled; author name is a parameter)
  ca/         Samsung's public developer CA certificates

See LICENSE in this folder.
"""
