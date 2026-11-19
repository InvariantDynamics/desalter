from email.message import Message

from refinery_sim.lab.hosted import authorized


def test_hosted_service_requires_credential_and_bound_identity():
    token = 'r' * 48
    headers = Message()
    required = {'Authorization': 'Bearer ' + token,
                'X-Refinery-Tenant': 'tenant-invariant-internal',
                'X-Refinery-Environment': 'staging',
                'X-Refinery-Actor': 'operator:test'}
    for key, value in required.items():
        headers[key] = value
    assert authorized(headers, token)
    for key in required:
        old = headers[key]
        del headers[key]
        assert not authorized(headers, token)
        headers[key] = old
    for key, value in [('Authorization', 'Bearer wrong'),
                       ('X-Refinery-Tenant', 'another-tenant'),
                       ('X-Refinery-Environment', 'production'),
                       ('X-Refinery-Actor', 'invalid actor')]:
        old = headers[key]
        headers.replace_header(key, value)
        assert not authorized(headers, token)
        headers.replace_header(key, old)
