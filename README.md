# Schema Guard API
An AI powered Database Schema Intelligence Platform designed to detect breaking database schema changes and provide warnings, analysis, recommendation, and feedback to automate schema detection changes.

To ensure structured and effective demonstration of the underlying technologies and system architecture, I use C4 Model to document the schema guard system.

## System Context
![System Context](docs/images/schema_guard_context_diagram.webp)

This system context diagram represents the high-level representation of the schema guard system. It shows the big picture along with its components. As you can see, the Schema guard user is a Developer. The Developer interacts with the main application which is the Database Schema System.

The Database Schema System interacts with external system such as the AI System for analyzing and suggesting migration strategies regarding breaking changes and Code Repository System to fetch latest database schema code and send updates to the Database Schema System for any code changes.



## Technology Stack
- **Backend**
    - Python
    - FastAPI
    - SQLAlchemy

- **Infrastructure**
    - PostgreSQL
    - Redis
    - Docker
    - Github Actions

- **AI**
    - OpenAI API

## Setting Up (Development)

**Environment Variables**
Before you can get started you have to setup your environment variables. Create your own copy of the env file and fill up the required variables. Copy the env example using this command to create your own .env file 
```bash
cp .env.example .env
```
Set `FRONTEND_ORIGIN` to the exact origin of the client application (for example,
`http://localhost:3000`). Credentialed browser requests are restricted to this
origin; configure the deployed client origin in production.
Set `API_ORIGIN` to the public origin of this FastAPI server (for example,
`http://localhost:8000`). The server builds the GitHub callback URL as
`<API_ORIGIN>/api/v1/auth/github/callback`; register that exact URL in the
GitHub OAuth app. GitHub login and callback traffic go directly to FastAPI.
The API issues an HttpOnly session cookie, and the client validates it through
the authenticated API endpoint.
If the API and client use different subdomains of the same domain in
production, set `SESSION_COOKIE_DOMAIN` to their shared parent domain (for
example, `.example.com`) so the browser sends the HttpOnly cookie to both.

### GitHub App repository setup

Configure `GITHUB_APP_ID`, `GITHUB_APP_SLUG`, and `GITHUB_APP_PRIVATE_KEY`
with the GitHub App credentials. Set the GitHub App's setup URL to
`<API_ORIGIN>/api/v1/repositories/github/setup` and grant it repository
metadata read and contents read permissions. The OAuth sign-in asks for
`read:org` so the setup callback can verify organization-admin access.
The user's OAuth token is encrypted at rest and is kept with the API session.
Use a random `SESSION_SECRET` of at least 32 characters. Users must already be signed in
to Schema Guard before opening `GET /api/v1/repositories/github/install`.
That endpoint redirects to GitHub and binds the setup callback to the signed-in
user.

After installation, `GET /api/v1/repositories/installations` lists that user's
active installations. Fetch repositories with
`GET /api/v1/repositories/authorized-repositories?installation_id=<id>&page=1&limit=10`;
`limit` defaults to 10 and can be increased up to 100. The response includes
`has_more` for loading later pages. Grant a repository using
`POST /api/v1/repositories/` with its installation ID and GitHub repository ID.
Include `openapi_path` to capture its first snapshot immediately, or configure
it later with `PUT /api/v1/repositories/{repository_id}/openapi-path`. The
configured file must be a UTF-8 OpenAPI 2.0 or 3.x JSON/YAML document no larger
than 1 MB.

## Development
Complete guide on workarounds during development and improvement of the api

### Schema Changes
Steps for changing database schemas using alembic for tracking migration and sqlalchemy for database schema

**Step 1:** For creating new migration
```
uv run alembic revision --autogenerate -m "<message here>"
```

**Step 2:** For updating new schema changes on database server
```
uv run alembic upgrade head
```