from ipaddress import IPv4Address, IPv6Address, ip_address

from starlette.datastructures import Headers
from starlette.types import Scope

from app.core.config import Network

type Address = IPv4Address | IPv6Address


def canonical_ip(value: str) -> Address:
    address = ip_address(value)
    if isinstance(address, IPv6Address):
        if address.scope_id is not None:
            raise ValueError("scoped address")
        return address.ipv4_mapped or address
    return address


def client_ip(scope: Scope, headers: Headers, trusted_proxies: tuple[Network, ...]) -> str:
    client = scope.get("client")
    if client is None:
        return "unknown"
    try:
        peer = canonical_ip(client[0])
    except ValueError:
        return "unknown"
    if not any(peer in network for network in trusted_proxies):
        return str(peer)
    forwarded = ", ".join(headers.getlist("x-forwarded-for"))
    if not forwarded:
        return str(peer)
    # Rightmost entries are closest to the app. Entries left of the first untrusted hop
    # are supplied by that hop and cannot change the subject.
    for value in reversed(forwarded.split(",")):
        try:
            hop = canonical_ip(value.strip())
        except ValueError:
            return str(peer)
        if not any(hop in network for network in trusted_proxies):
            return str(hop)
    return str(peer)
