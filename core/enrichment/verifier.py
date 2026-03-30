"""Bot identity verification — forward-confirmed rDNS + IP range check.

Slow path only. Used to verify that AI crawler requests genuinely originate
from the claimed provider (e.g., GPTBot actually comes from OpenAI IPs).

Steps:
1. Reverse DNS: resolve client_ip → hostname (PTR query)
2. Forward DNS: resolve hostname → IP (A/AAAA query)
3. Confirm forward-resolved IP matches original client_ip
4. Check IP against published ranges from OpenAI, Anthropic, Google, Perplexity
"""

from __future__ import annotations


async def verify_bot_identity(
    client_ip: str,
    expected_rdns_suffixes: list[str],
    expected_ip_ranges: list[str],
) -> bool:
    """Verify a bot's identity via rDNS + forward confirmation + IP range.

    Args:
        client_ip: The IP address to verify.
        expected_rdns_suffixes: Expected hostname suffixes (e.g., [".openai.com"]).
        expected_ip_ranges: Known IP CIDR ranges for the bot provider.

    Returns:
        True if the IP is verified as belonging to the claimed bot provider.
    """
    raise NotImplementedError
