# Spotter

Spotter is a student parking website for CSUF. Students can create an account,
log the structure and level where they parked, mark when they leave, and review
their recent parking history.

## Features

- CSUF student account signup and login
- Parking location logging by structure and level
- Active parking session and recent history on the dashboard
- Sample parking board on the home page

**Availability note:** The parking board contains illustrative sample figures.
It is not connected to live campus occupancy data and should not be used to
choose a structure based on current availability. (YET)

## Requirements

- Python 3.9 or later
- pip

## Run locally

From the repository root, create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

On Windows PowerShell, activate it with:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
```

Install dependencies and start the Flask app:

```bash
python -m pip install -r account_creation/requirements.txt
python app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000) in your browser. The app
creates `parking_accounts.db` in the repository root when it first runs.

## Demo walkthrough

1. Select **Sign up** and create an account using an `@csu.fullerton.edu`
   email address. Passwords must be at least 10 characters.
2. Log in and choose a parking structure and level on the dashboard.
3. Use **I've left** to end the active parking session.
4. Review the saved entry in **Your recent parking**, then log out.

Use a demo account and avoid entering real or sensitive information during a
presentation.

## Run tests

From the repository root:

```bash
python -m unittest discover -s account_creation/tests -v
```

## Demo-only security note

This project is intended for local classroom demonstrations. Do not expose the
development server publicly or use it for real student accounts. The app uses
Flask's development server when started with `python app.py`.
