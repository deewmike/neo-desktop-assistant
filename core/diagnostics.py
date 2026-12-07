"""Opt-in routing telemetry with fields chosen at the call sites."""

import logging

LOG = logging.getLogger('NEO.Debug')


def trace(phase, **fields):
    if LOG.isEnabledFor(logging.DEBUG):
        LOG.debug('%s %s', phase, ' '.join(f'{key}={value}' for key, value in fields.items()))


def enabled():
    return LOG.isEnabledFor(logging.DEBUG)
