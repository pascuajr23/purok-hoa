# HOA Solutions

One website for many homeowners associations. You create each one at `/platform/`; nobody can register themselves. Demo requests from the landing page arrive there too. Each gets a private portal at `<name>.yourdomain.com`.

## Run it on your computer

    export DEBUG=1
    uv run manage.py migrate && uv run manage.py createcachetable && uv run manage.py demo
    uv run manage.py runserver

- Landing page: http://localhost:8000
- Sample association: http://demo.localhost:8000. Accounts and password are in `core/management/commands/demo.py`.
- Create your owner account with `uv run manage.py createsuperuser`, then add associations at http://localhost:8000/platform/.
- Emails, including password links, print in the terminal.
- `uv run manage.py worker` sends queued messages and runs automatic billing.
- Tests: `uv run manage.py test --parallel`

## Put it on your server

1. Point two DNS records at the server: `A yourdomain.com` and `A *.yourdomain.com`. Open ports 80 and 443.
2. Install Docker, copy this folder over, then `cp .env.example .env` and fill it in.
3. `docker compose pull && docker compose up -d`
4. `docker compose exec web python manage.py createsuperuser`, then sign in at `https://yourdomain.com/platform/` to add associations, and to activate, extend or suspend associations and turn on SMS.

Every push to `main` builds `ghcr.io/pascuajr23/purok-hoa:latest` on GitHub. To update the server: `git pull && docker compose pull && docker compose up -d`. To build on the server instead, use `docker compose up -d --build`.

If nginx or another program already uses ports 80 and 443, remove the `caddy` service, publish port 8000 from `web` on 127.0.0.1, and proxy both names to it. Pass `Host`, and set `X-Forwarded-Proto` and `X-Forwarded-For`. You then need your own wildcard certificate.

Back up daily: `docker compose exec -T db pg_dump -U hoa hoa > backup.sql`, plus the `media` volume, which holds uploads.

## Where things are

- `core/modules.py`: every record type and who can see or change it. Start here to add a feature.
- `core/billing.py`: dues, penalties, balances and reports.
- `core/middleware.py`: subdomain to association.
