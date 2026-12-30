# HOA Solutions

One website for many homeowners associations. You create each one at `/platform/`; nobody can register themselves. Demo requests from the landing page arrive there too. Each gets a private portal at `<name>.yourdomain.com`.

## Run it on your computer

    (cd frontend && npm ci && npm run build)
    export DEBUG=1
    uv run manage.py migrate && uv run manage.py createcachetable && uv run manage.py demo
    uv run manage.py runserver

- Landing page: http://localhost:8000
- Sample association: http://demo.localhost:8000. Accounts and password are in `core/management/commands/demo.py`.
- Create your owner account with `uv run manage.py createsuperuser`, then add associations at http://localhost:8000/platform/.
- Emails, including password links, print in the terminal.
- `uv run manage.py worker` sends queued messages and runs automatic billing.
- Working on the screens: `cd frontend && npm run watch`, then reload the page. Run `npm run build` once at the end, because it also draws the landing page ahead of time.
- Tests: `uv run manage.py test --parallel`

## Put it on your server

1. Point two DNS records at the server: `A yourdomain.com` and `A *.yourdomain.com`. Open ports 80 and 443.
2. Install Docker, copy this folder over, then `cp .env.example .env` and fill it in.
3. `docker compose pull && docker compose up -d`
4. `docker compose exec web python manage.py createsuperuser`, then sign in at `https://yourdomain.com/platform/` to add associations, and to activate, extend or suspend associations and turn on SMS.

Every push to `main` runs the tests on Postgres and, if they pass, builds `ghcr.io/pascuajr23/purok-hoa:latest` on GitHub. To update the server: `git pull && docker compose pull && docker compose up -d`. To build on the server instead, use `docker compose up -d --build`.

If nginx or another program already uses ports 80 and 443, remove the `caddy` service, publish port 8000 from `web` on 127.0.0.1, and proxy both names to it. Pass `Host`, and set `X-Forwarded-Proto` and `X-Forwarded-For`. You then need your own wildcard certificate.

Back up daily: `docker compose exec -T db pg_dump -U hoa hoa > backup.sql`, plus the `media` volume, which holds uploads.

To hear about failures, point a monitor such as Gatus or Uptime Kuma at `https://yourdomain.com/health`. It answers 200 when all is well. It answers 503 when the worker has stopped for 10 minutes, billing hasn't succeeded for every association in 3 hours, or messages have been failing completely for 30 minutes. Run the monitor on another machine if you can, or it goes down together with the server.

## Staff and permissions

An administrator adds staff under Staff & permissions. Each role is a starting point, and any person's access can be changed there.

- Cashier: finds a unit, takes the payment at the office, prints the receipt.
- Collector: sees which houses have a balance, street by street, takes payments and logs visits.
- Guard: logs visitors by type, collects entry fees, checks plates, writes incidents. Set the fees under Visitor types & fees.
- Officer: all records, money and reports, but not settings or staff.

Cash that anyone collects stays under their name until an officer receives it in Cash turnover.

## Where things are

- `core/modules.py`: every record type and who can see or change it. It also holds the roles. Start here to add a feature.
- `core/billing.py`: dues, penalties, balances and reports.
- `core/desk.py`: the cashier, collector, cash turnover and gate screens. `core/platform.py`: the owner's pages.
- `core/pages.py`: how a view hands its data to React. The first visit gets HTML with the data inside, later ones get only the data.
- `frontend/src`: the React screens. `store.js` moves between pages and runs the side panel, `ui.jsx` has the shared parts.
- `core/middleware.py`: subdomain to association.
