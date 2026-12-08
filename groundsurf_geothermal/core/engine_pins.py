"""Public source integrity metadata, not credentials.

Each hash is a verified SHA-256 of a named engine file, or a public git commit ID.
Inline detect-secrets allowlist annotations apply only to these public values.
Do not add credentials or runtime secrets to this module.
"""

PULSE_ENGINE = {
    'baseline': '3af69dd',
    'files': {
        'core.js': '69ce20e52afdbc7f1a858a97867cd0cbb23a371e12456c476114902c182618e8',  # pragma: allowlist secret
        'geology.js': 'ddbdbd9f455af84cf53cc44700cb6e4ad0f87d5a0cc946f8d2c2ef796ccbba20',  # pragma: allowlist secret
        'headless.js': 'b65822bf1e51c32bfd6cdb137f74c9123cca2045816314f4c0632260efee60ee',  # pragma: allowlist secret
    },
}

SEASONAL_ENGINE = {
    'commit': 'cdc4f95c013aa4ea8817eab85479bbaedcf3f35d',  # pragma: allowlist secret
    'version': '0.5.1',
    'files': {
        'package.json': '8560bd18c505ed3fb6eb7a18ed9fbcbcd2453d6503a76557091de30cb7f1e755',  # pragma: allowlist secret
        'core.js': '70ebc7997f73ae2fcd1c9eaf7abafe2b936e6fb3416055c043a04c7e06f1b0e1',  # pragma: allowlist secret
        'borefield.js': '78f0bde0f75197a496ff07d49b22919660656696cf5dcc79ff54f718564894dd',  # pragma: allowlist secret
        'seasonal.js': '98ae21f05ba02be28f5511196b9b8a7902fb96780e1132ff716a489940c73126',  # pragma: allowlist secret
        'fls.js': '1607c6c781e6bd072a9b7645986eef052cf4221decfbe83fc1308ec4aa5155d8',  # pragma: allowlist secret
        'ensemble.js': 'ab7c0ac3edbc86b7bd7913dd007443b2652c9c5a23a607ea8276a85368e8fa34',  # pragma: allowlist secret
        'compare.js': '51d9dfccde8eb12da51ca24f2a915eb39cad2afdb835b8cf212c81dd5ee40102',  # pragma: allowlist secret
        'robust.js': '4de6af0c7c5d41144e0d480a530253d0fd973b574ab767427078ddebb14d6937',  # pragma: allowlist secret
        'simulate.py': '0e4bde8999c557d2a01cd5fafbba040925a1bb277d74307b0726246b80618948',  # pragma: allowlist secret
        'peaks.py': 'b1b56b86296b5cf323a7f0a000e2a2ea5482d691c22146a50844567c0ddf2b65',  # pragma: allowlist secret
        'requirements-engine.txt': 'bf6ddba9fa9316ad1ef81ac5807b72624c8b9e81125fe65b2173730bea06c148',  # pragma: allowlist secret
    },
    'packages': {'pygfunction': '2.3.1', 'numpy': '1.26.4', 'scipy': '1.13.1', 'secondarycoolantprops': '1.5', 'typing_extensions': '4.12.2', 'click': '8.1.8'},
}

