# CollabDocs API

A backend API for **CollabDocs**, a simplified Notion / Google Docs: users create workspaces, invite collaborators with roles, write documents that keep a full version history, leave threaded comments, tag documents, and every change is recorded in an audit log.

Built with **Django REST Framework** and **PostgreSQL**. API only: Postman is the client.

## Demo video

**[Watch the CollabDocs demo (Link : CollabDoc)](https://drive.google.com/file/d/1mEYXJ43tzCE6HiWLpm0qMWDryYVAHx22/view?usp=drive_link)**

The video shows: an atomic transaction rolling back on failure, the request-logging middleware output, the stats and summary aggregation endpoints, and the AuditLog entry written by the `post_save` signal after a document update.

---

## Tech stack

| Component | Version |
|---|---|
| Python | 3.10 or newer |
| Django | 5.2 |
| Django REST Framework | 3.15 |
| PostgreSQL | 16 (via Docker) |
| psycopg | 3.2 |
| python-dotenv | 1.0 |

All dependencies are pinned in `requirements.txt`.

## Project structure

```
collabdocs/
├── config/
│   ├── settings.py          # settings; secrets and DB credentials read from .env
│   └── urls.py              # mounts the API at /api/
├── core/
│   ├── models.py            # the 8 models
│   ├── serializers.py       # validation, SerializerMethodFields
│   ├── views.py             # ModelViewSets + @action endpoints
│   ├── urls.py              # DefaultRouter registrations
│   ├── signals.py           # post_save on Document -> AuditLog
│   ├── middleware.py        # request logging middleware
│   ├── utils.py             # 409 Conflict exception, UUID/date parsing, explicit 404 helper
│   ├── apps.py              # connects the signals in ready()
│   └── migrations/
├── docker-compose.yml       # PostgreSQL service
├── .env.example             # required environment variables (copy to .env)
├── requirements.txt
└── CollabDocs.postman_collection.json
```

---

## Setup

### Prerequisites

- Python 3.10+
- Docker with Docker Compose
- Postman (desktop app), for testing

### 1. Clone and create a virtual environment

```bash
git clone https://github.com/AbhishekSajjanaratgit/Collabdocs.git
cd collabdocs
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure environment variables

```bash
cp .env.example .env
```

Edit `.env` and set real values. Generate a secret key and a database password with:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(50))"   # SECRET_KEY
python3 -c "import secrets; print(secrets.token_urlsafe(24))"   # DB_PASSWORD
```

| Variable | Description | Example |
|---|---|---|
| `SECRET_KEY` | Django secret key | *(generated)* |
| `DEBUG` | `True` for development | `True` |
| `ALLOWED_HOSTS` | Comma-separated, no spaces | `localhost,127.0.0.1` |
| `DB_NAME` | Database name | `collabdocs` |
| `DB_USER` | Database user | `collabdocs_user` |
| `DB_PASSWORD` | Database password | *(generated)* |
| `DB_HOST` | Database host | `localhost` |
| `DB_PORT` | Database port | `5432` |

`.env` is listed in `.gitignore` and is never committed. Set `DB_PASSWORD` before the first `docker compose up`: PostgreSQL only reads it when the database volume is first created.

### 3. Start PostgreSQL

```bash
docker compose up -d
```

If port 5432 is already in use by a local PostgreSQL, set `DB_PORT=5433` in `.env`.

## Apply migrations

```bash
python3 manage.py migrate
```

To check that migrations apply cleanly from scratch, wipe the database volume first:

```bash
docker compose down -v
docker compose up -d
python3 manage.py migrate
```

## Run the server

```bash
python3 manage.py runserver
```

The API is available at **http://localhost:8000/api/**. Each request is logged in the console by the custom middleware, for example:

```
[POST] /api/documents/ -> 201 (38.41 ms)
```

To stop PostgreSQL: `docker compose down` (data is kept) or `docker compose down -v` (data is deleted).

---

## Testing with Postman

1. In Postman, click **Import** and select `CollabDocs.postman_collection.json` from the repository root.
2. Start the server (see above).
3. Right-click the collection and choose **Run collection**, or run the folders top to bottom: **Users → Workspaces → Tags → Documents → Comments → Audit Logs**.

Each create request saves its returned ID (`alice_id`, `ws_id`, `doc_id`, ...) into a collection variable that later requests use, and every request has a test checking its status code. Emails, phone numbers and tag names include a timestamp, so the collection can be run repeatedly.

The **Documents → Rollback demo** checks expect a fresh database (they count "created" audit entries). Reset with `docker compose down -v && docker compose up -d && python3 manage.py migrate` before running the whole collection again.

If the server runs somewhere other than `http://localhost:8000`, change the `base_url` collection variable.

---

## API endpoints

There is no authentication in scope. The acting user is passed in the request body (`owner`, `created_by`, `saved_by`, `added_by`, `author`), and role-based rules are enforced from the workspace membership.

### Users

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/users/` | Create a user |
| GET | `/api/users/{id}/` | Get a user by ID |

### Workspaces

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/workspaces/` | Create a workspace; the owner is added as an admin member in the same transaction |
| GET | `/api/workspaces/{id}/` | Get a workspace with its member count |
| POST | `/api/workspaces/{id}/members/` | Add a member with a role (admins only; duplicate returns 409) |
| GET | `/api/workspaces/{id}/members/` | List members with their roles (`?role=editor`) |
| GET | `/api/workspaces/{id}/summary/` | Document count, member count, total comments, documents by status, members by role |

### Documents

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/documents/` | Create a document and its first version (admins and editors only) |
| PUT | `/api/documents/{id}/` | Update a document; saves a new version (requires `saved_by`) |
| GET | `/api/documents/` | List documents: `?workspace=`, `?status=draft,published`, `?tag=`, `?search=` (title or content), `?updated_after=`, `?updated_before=` |
| GET | `/api/documents/{id}/versions/` | All versions in order (`?from_version=`) |
| GET | `/api/documents/{id}/stats/` | Version count, comment count, contributor count |
| POST | `/api/documents/{id}/tags/` | Add one or more existing tags: `{"tags": ["python", "api"]}` |

### Comments

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/comments/` | Add a top-level comment, or a reply by setting `parent` |
| GET | `/api/comments/?document={id}` | List a document's comments as a thread (replies nested) |

### Tags and audit logs

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/tags/` | Create a tag (duplicate returns 409) |
| GET | `/api/audit-logs/` | Audit logs: `?actor=`, `?from=YYYY-MM-DD`, `?to=YYYY-MM-DD`, `?model_name=`, `?action=` |

### Example requests

```jsonc
// POST /api/users/
{ "first_name": "Alice", "last_name": "Rao", "email": "alice@example.com", "phone": "9876543210" }

// POST /api/workspaces/
{ "name": "Engineering", "owner": "<alice_id>" }

// POST /api/workspaces/{id}/members/
{ "user": "<bob_id>", "role": "editor", "added_by": "<alice_id>" }

// POST /api/documents/
{ "title": "API spec", "content": "First draft", "workspace": "<workspace_id>", "created_by": "<bob_id>", "status": "draft" }

// PUT /api/documents/{id}/
{ "content": "Second draft", "status": "published", "saved_by": "<alice_id>" }

// POST /api/comments/   (omit "parent" for a top-level comment)
{ "document": "<document_id>", "author": "<alice_id>", "content": "Thanks!", "parent": "<comment_id>" }
```

### Error responses

| Status | When |
|---|---|
| 400 | Validation errors: invalid email or phone, blank title, invalid status, malformed UUID or date, missing `saved_by` on update, reply to a comment on another document |
| 403 | Role rules: only admins add members, only admins and editors create or edit documents, only members comment |
| 404 | Resource does not exist, or tag names not yet created |
| 409 | Duplicate workspace member or duplicate tag name |

---

## Design notes

### Data model

- **8 models**: User, Workspace, WorkspaceMember, Document, DocumentVersion, Comment, Tag, AuditLog.
- Every primary key is a `UUIDField(default=uuid.uuid4, editable=False)`, shared through an abstract base model.
- Enumerations use `TextChoices`: `WorkspaceMember.Role` (admin, editor, viewer), `Document.Status` (draft, published, archived) and `AuditLog.Action`.
- `UniqueConstraint` on WorkspaceMember `(workspace, user)`, and on DocumentVersion `(document, version_number)` as a safeguard.
- `Comment.parent` is a self-referential foreign key (`related_name="replies"`) for threaded replies.
- `Tag.documents` is a `ManyToManyField` to Document (`related_name="tags"`).

### Transactions and data integrity

- **Workspace creation**: the workspace, the owner's admin membership and an audit entry are written in one `transaction.atomic()` block.
- **Document create and update**: the document save, the new `DocumentVersion` (`version_number = document.versions.count() + 1`) and the signal's AuditLog entry all happen in one atomic block. Updates lock the row with `select_for_update()` so concurrent saves cannot produce the same version number.
- **Duplicates**: an `IntegrityError` from the database's unique constraint is caught and returned as **409 Conflict** (members and tags).
- **Missing objects**: `DoesNotExist` is handled explicitly and returned as a 404 with a descriptive message.

### Rollback demo

In DEBUG mode only, sending the header `X-Simulate-Failure: true` to `POST /api/documents/` raises an error after the document has been saved inside the atomic block. The response is a 500, and the document, its version and its AuditLog entry are all rolled back. This is used in the demo video and in the Postman **Rollback demo** folder. Without the header, or with `DEBUG=False`, the endpoint behaves normally.

### Signals

`core/signals.py` connects a `post_save` receiver on Document (registered in `CoreConfig.ready()`). It writes an AuditLog entry with the actor, the action (`created` or `updated`), `model_name="Document"` and the document's ID.

Django sets `instance._state.adding` to `False` before `post_save` fires, so reading it there would mark every save as an update. A `pre_save` receiver captures `_state.adding` while it is still accurate, and the `post_save` receiver uses that value.

### Middleware

`core.middleware.RequestLoggingMiddleware` is registered first in `MIDDLEWARE`, so its timing covers the whole request. It prints the HTTP method, path, response status code and time taken in milliseconds for every request.

### Query optimisation

- `select_related` on every endpoint that returns nested user, workspace or document data; `prefetch_related` for tags and comment replies.
- Filters use lookups: `__icontains`, `__in`, `__iexact`, and `__gte` / `__lte` for date ranges.
- `Q` objects provide OR search across document title and content.
- `annotate()` and `aggregate()` with `Count` in workspace detail, workspace summary, document stats, document list and tag list.
- `values_list()` where only IDs or names are needed (contributor IDs, tag names, role lookup).
