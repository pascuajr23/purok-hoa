# Roadmap

Written December 30, 2026, from the code and the state of the live site. Items are in order: finish a stage before starting the next one. There are no dates, because the pace depends on how many associations sign up.

Size is a rough guide to the code involved: **S** is one or two files, **M** is a feature with its own screen or table, **L** changes how several parts work.

## Where the app is now

The core product is built: records, dues and penalties, office and house-to-house collection, cash turnover, gate passes, bookings, polls, violations, documents, staff permissions, and the owner's `/platform/` pages. Associations are kept separate and there are tests for it. The live site has one association, and its database and uploads are backed up every night.

What is missing is mostly around the product: people can't get in easily, officers aren't told when something needs them, and there is no record of who has paid for the service.

## Stage 1: Ready for real homeowners

**Done when** an association can invite all its homeowners in one sitting, and you hear about a failure before they do.

| # | Item | Why | Size |
|---|---|---|---|
| 1.1 | Set up email on the live site | Without it there are no invitations, password resets or dues notices. Each person needs a sign-in link you create by hand. This is server setup, not code. | S |
| 1.2 | Run the tests before publishing the image | `image.yml` publishes every push to `main` without testing it. Include Postgres, because the live site uses it and local tests use SQLite. | S |
| 1.3 | Invite all homeowners at once | Invitations are sent one person at a time. That doesn't work for 300 units. Send through the message queue so failures are retried. | M |
| 1.4 | Tell staff when something is waiting | New payments, complaints, bookings and vehicle registrations only change a count on the dashboard. Nobody gets a message. | S |
| 1.5 | Alerts for the site and the worker | Billing and message failures are only written to the log. Alert when the site is down, the worker stops, or a billing run fails. | S |
| 1.6 | Privacy notice and terms | The app stores names, phone numbers, contracts, vehicle papers and incident reports, but has no privacy page. Have someone who knows the Data Privacy Act (RA 10173) review the text. | S |
| 1.7 | Two-step sign-in for the platform owner | That one password can reset any account in every association. | M |

## Stage 2: Ready to charge for

**Done when** you can tell who has paid, and a new association can go live without your help after its portal is opened.

| # | Item | Why | Size |
|---|---|---|---|
| 2.1 | Subscription records | An association is only trial, active or suspended. Add a plan, a paid-until date and a list of payments, then reuse the trial warning for renewals. | M |
| 2.2 | Sign in with a mobile number | Every account needs an email address, so homeowners without one can't use the portal at all. Needs SMS codes, which cost money per message. | L |
| 2.3 | Import more than units and owners | The import adds new units with one owner each. Tenants, household members and vehicles are typed in by hand. | M |
| 2.4 | Charge booking fees | An amenity shows a fee, but approving a booking doesn't add it to the unit's account. Violation fines already do this, so follow them. | S |
| 2.5 | Record bond money properly | A bond's amount appears in no report, and its refund leaves no money trail. Show bonds held separately from income. | M |
| 2.6 | Download everything at once | The landing page promises boards can take their data with them. Today that is one CSV per list, without the uploaded files. | M |

## Stage 3: Less work for officers

**Done when** the treasurer's monthly work is checking exceptions, not every payment.

| # | Item | Why | Size |
|---|---|---|---|
| 3.1 | Online payment that confirms itself | Homeowners upload a receipt and the treasurer checks each one. A gateway such as PayMongo or Maya could verify payments by itself. See decision 1. | L |
| 3.2 | Match payments to a bank or GCash statement | Upload the statement and match by reference number and amount. Useful with or without 3.1. | M |
| 3.3 | Budget against actual spending | Reports show what was spent, but not what the board approved. | M |
| 3.4 | Payment plans for overdue units | Collectors can log one promised date, but there is no way to agree on installments. | M |
| 3.5 | Repeating events and maintenance jobs | Garbage schedules and routine upkeep are entered one at a time. | S |

## Stage 4: Growth

Start these only when associations ask for them.

- **Install on the phone, with push notifications.** Cheaper than SMS and needs no app store. (M)
- **Gate screen that works without internet.** The guard can't check passes when the connection drops. Move this to Stage 2 if the first associations have weak signal at the gate. (L)
- **Filipino language option.** Start with the homeowner, guard and collector screens. (M)
- **Election features.** Quorum, proxies and several positions on one ballot. Polls handle one question with one vote per unit. (L)
- **More than one worker or server.** `deliver()` in `core/notify.py` is safe with one worker only, and uploads sit on one disk. (M)

## Decisions for you

1. **Will money ever pass through the app?** The landing page says it never holds an association's money. For 3.1, each association should have its own gateway account so that stays true.
2. **How will you charge?** Per unit, per association, or by size. 2.1 depends on this.
3. **Who pays for SMS?** 2.2 makes SMS part of signing in, so it can no longer be an extra.

## Not planned

- Native iPhone and Android apps. The site already works on phones, and Stage 4 covers installing it.
- Full accounting with a general ledger. Export to the bookkeeper's software instead.
- Associations signing themselves up. You open each portal after a demo.
- CCTV, boom barrier and RFID connections.
