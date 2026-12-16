# SWARM private mobile monitoring (Windows)

This is an optional setup guide, not an automatic deployment. SWARM stays local,
paper-only, and bound to 127.0.0.1:8766. No router port forwarding, public reverse
tunnel, firewall exception, API key, Render change or paid service is required.

## One-time setup

1. Keep the existing dashboard and engine running. Verify the local report in
   an elevated PowerShell window: `Invoke-RestMethod http://127.0.0.1:8766/api/report | Select-Object release,generated_at,closed_trades`.
2. Install Tailscale from https://tailscale.com/download on the Windows PC and
   your phone. Sign into the same personal tailnet on both, selecting the free
   Personal plan for non-commercial use. Do not purchase or enable a trial.
   Use a tailnet containing only devices/users you trust; existing shared
   networks need an appropriate restrictive access policy.
3. In a second elevated PowerShell window, run `tailscale serve status` and
   `tailscale funnel status`. If an existing service occupies port 8443 or is
   publicly shared, do not overwrite it; resolve that configuration first.
4. Run `tailscale serve --bg --https=8443 8766`. If prompted, enable HTTPS via
   the official Tailscale flow and repeat. HTTPS certificate issuance can
   make the machine/tailnet DNS name visible in public certificate logs.
   Confirm the output says the URL is available within your tailnet only.
   Do not use Funnel.
5. Open the exact HTTPS URL printed by Serve on your signed-in phone with
   Tailscale connected. Check Overview and P&L; this is the same running ledger.
6. Disconnect Tailscale on your phone and verify the URL no longer works,
   then reconnect and confirm access. No public access should exist.

To disable only this Serve listener, run `tailscale serve --https=8443 off`.
Use `tailscale serve status` to verify. This does not stop the SWARM engine.

The PC must stay awake, online, authenticated to Tailscale and running SWARM.
Tailscale Serve does not start the Python engine after a reboot. The dashboard
and API provide read-only access but contain detailed simulated account and
strategy data. Do not share the private URL or credentials with others.
The assistant cannot join your personal tailnet or directly read your localhost
report; export a report if you want an independent analysis.

Official references:
- https://tailscale.com/docs/features/tailscale-serve
- https://tailscale.com/docs/reference/tailscale-cli/serve
- https://tailscale.com/docs/install/windows
- https://tailscale.com/pricing

This configuration has not been applied or tested on the user's PC.
