# Black-Scholes pricing and Greeks, vendored so this agent has no dependency on other samples.
"""
Black-Scholes-Merton math (pure Python, no dependencies).
Shared by the MCP server (tool/bs_pricer_server.py) and the AWS Lambda action group
(bedrock_agent/), so both platforms return identical numbers.
"""

import math


def _norm_cdf(x: float) -> float:
    """Standard normal cumulative distribution N(x)."""
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    """Standard normal density n(x)."""
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def black_scholes(
    option_type: str, spot: float, strike: float, years_to_expiry: float,
    rate: float, volatility: float, dividend_yield: float = 0.0,
) -> dict:
    """Price a European option and return price + Greeks. Raises ValueError on bad input."""
    if option_type not in ("call", "put"):
        raise ValueError("option_type must be 'call' or 'put'")
    if spot <= 0 or strike <= 0:
        raise ValueError("spot and strike must be positive")
    if years_to_expiry <= 0:
        raise ValueError("years_to_expiry must be positive")
    if volatility <= 0:
        raise ValueError("volatility must be positive (e.g. 0.20 for 20%)")

    S, K, T, r, sigma, q = spot, strike, years_to_expiry, rate, volatility, dividend_yield
    sqrtT = math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma**2) * T) / (sigma * sqrtT)
    d2 = d1 - sigma * sqrtT
    disc_r, disc_q = math.exp(-r * T), math.exp(-q * T)

    if option_type == "call":
        price = S * disc_q * _norm_cdf(d1) - K * disc_r * _norm_cdf(d2)
        delta = disc_q * _norm_cdf(d1)
        theta = (-S * disc_q * _norm_pdf(d1) * sigma / (2 * sqrtT)
                 - r * K * disc_r * _norm_cdf(d2) + q * S * disc_q * _norm_cdf(d1))
        rho = K * T * disc_r * _norm_cdf(d2)
    else:
        price = K * disc_r * _norm_cdf(-d2) - S * disc_q * _norm_cdf(-d1)
        delta = -disc_q * _norm_cdf(-d1)
        theta = (-S * disc_q * _norm_pdf(d1) * sigma / (2 * sqrtT)
                 + r * K * disc_r * _norm_cdf(-d2) - q * S * disc_q * _norm_cdf(-d1))
        rho = -K * T * disc_r * _norm_cdf(-d2)

    gamma = disc_q * _norm_pdf(d1) / (S * sigma * sqrtT)
    vega = S * disc_q * _norm_pdf(d1) * sqrtT

    return {
        "option_type": option_type,
        "price": round(price, 6),
        "delta": round(delta, 6),
        "gamma": round(gamma, 6),
        "vega_per_1pct_vol": round(vega / 100, 6),
        "theta_per_day": round(theta / 365, 6),
        "rho_per_1pct_rate": round(rho / 100, 6),
        "d1": round(d1, 6),
        "d2": round(d2, 6),
        "model": "Black-Scholes-Merton, European exercise, continuous dividend yield",
    }
