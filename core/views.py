from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from .models import AuditLog, Comment, Document, DocumentVersion, Tag, User, Workspace, WorkspaceMember
from .serializers import (
    AddTagsSerializer, AuditLogSerializer, CommentSerializer, DocumentSerializer,
    DocumentVersionSerializer, TagSerializer, UserSerializer, WorkspaceMemberSerializer,
    WorkspaceSerializer,
)
from .utils import Conflict, get_or_404, parse_date_param, parse_uuid


# ---------------------------------------------------------------- Users (2)
class UserViewSet(viewsets.ModelViewSet):
    """POST /api/users/ , GET /api/users/{id}/"""
    serializer_class = UserSerializer
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        qs = User.objects.order_by("-created_at")
        if search := self.request.query_params.get("search"):
            qs = qs.filter(
                Q(first_name__icontains=search) | Q(last_name__icontains=search) | Q(email__icontains=search)
            )
        return qs


# ----------------------------------------------------------- Workspaces (5)
class WorkspaceViewSet(viewsets.ModelViewSet):
    serializer_class = WorkspaceSerializer
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        qs = (
            Workspace.objects.select_related("owner")
            .annotate(member_count=Count("members", distinct=True))
            .order_by("-created_at")
        )
        if self.action == "list":
            p = self.request.query_params
            if name := p.get("name"):
                qs = qs.filter(name__icontains=name)
            if owner := p.get("owner"):
                qs = qs.filter(owner_id=parse_uuid(owner, "owner"))
            if (active := p.get("is_active")) is not None:
                qs = qs.filter(is_active=active.lower() == "true")
        return qs

    # POST /api/workspaces/  -> workspace + owner as admin, atomically
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            workspace = serializer.save()
            WorkspaceMember.objects.create(
                workspace=workspace, user=workspace.owner, role=WorkspaceMember.Role.ADMIN
            )
            AuditLog.objects.create(
                actor=workspace.owner, action=AuditLog.Action.CREATED,
                model_name="Workspace", object_id=str(workspace.id),
            )
        workspace = self.get_queryset().get(pk=workspace.pk)   # re-fetch with member_count
        return Response(self.get_serializer(workspace).data, status=status.HTTP_201_CREATED)

    # GET /api/workspaces/{id}/  -> handled by ModelViewSet.retrieve + annotate()

    # GET + POST /api/workspaces/{id}/members/
    @action(detail=True, methods=["get", "post"])
    def members(self, request, pk=None):
        workspace = self.get_object()

        if request.method == "GET":
            qs = workspace.members.select_related("user").order_by("joined_at")
            if role := request.query_params.get("role"):
                qs = qs.filter(role__in=[r.strip() for r in role.split(",")])
            return Response(WorkspaceMemberSerializer(qs, many=True).data)

        serializer = WorkspaceMemberSerializer(data=request.data, context={"workspace": workspace})
        serializer.is_valid(raise_exception=True)
        added_by = serializer.validated_data.pop("added_by")
        try:
            with transaction.atomic():
                member = serializer.save(workspace=workspace)
                AuditLog.objects.create(
                    actor=added_by, action=AuditLog.Action.MEMBER_ADDED,
                    model_name="WorkspaceMember", object_id=str(member.id),
                )
        except IntegrityError:
            raise Conflict("This user is already a member of the workspace.")
        return Response(WorkspaceMemberSerializer(member).data, status=status.HTTP_201_CREATED)

    # GET /api/workspaces/{id}/summary/
    @action(detail=True, methods=["get"])
    def summary(self, request, pk=None):
        workspace = self.get_object()
        totals = Workspace.objects.filter(pk=workspace.pk).aggregate(
            document_count=Count("documents", distinct=True),
            member_count=Count("members", distinct=True),
            total_comments=Count("documents__comments", distinct=True),
        )
        by_status = (
            workspace.documents.order_by().values("status").annotate(count=Count("id"))
        )
        by_role = (
            workspace.members.order_by().values("role").annotate(count=Count("id"))
        )
        return Response({
            "workspace": str(workspace.id),
            "name": workspace.name,
            **totals,
            "documents_by_status": {row["status"]: row["count"] for row in by_status},
            "members_by_role": {row["role"]: row["count"] for row in by_role},
        })


# ------------------------------------------------------------ Documents (6)
class DocumentViewSet(viewsets.ModelViewSet):
    serializer_class = DocumentSerializer
    http_method_names = ["get", "post", "put", "head", "options"]

    def get_queryset(self):
        qs = (
            Document.objects.select_related("workspace", "created_by")
            .prefetch_related("tags")
            .annotate(version_count=Count("versions", distinct=True))
        )
        if self.action != "list":
            return qs

        p = self.request.query_params
        if ws := p.get("workspace"):
            qs = qs.filter(workspace_id=parse_uuid(ws, "workspace"))
        if st := p.get("status"):
            statuses = [s.strip() for s in st.split(",")]
            invalid = set(statuses) - set(Document.Status.values)
            if invalid:
                raise ValidationError({"status": f"Invalid status: {', '.join(sorted(invalid))}. "
                                                 "Use draft, published or archived."})
            qs = qs.filter(status__in=statuses)
        if tag := p.get("tag"):
            qs = qs.filter(tags__name__iexact=tag.strip())
        if search := p.get("search"):
            # Q objects -> OR filter across title and content
            qs = qs.filter(Q(title__icontains=search) | Q(content__icontains=search))
        if after := p.get("updated_after"):
            qs = qs.filter(updated_at__date__gte=parse_date_param(after, "updated_after"))
        if before := p.get("updated_before"):
            qs = qs.filter(updated_at__date__lte=parse_date_param(before, "updated_before"))
        return qs.order_by("-updated_at").distinct()

    # ------------------------------------------------------------------
    # ORIGINAL create() (before the rollback demo hook), kept for reference:
    # ------------------------------------------------------------------
    # # POST /api/documents/  -> document + version 1 (+ audit via signal), atomically
    # def create(self, request, *args, **kwargs):
    #     serializer = self.get_serializer(data=request.data)
    #     serializer.is_valid(raise_exception=True)
    #     serializer.validated_data.pop("saved_by", None)        # not a model field
    #     with transaction.atomic():
    #         document = serializer.save()                        # post_save signal -> AuditLog
    #         DocumentVersion.objects.create(
    #             document=document,
    #             content=document.content,
    #             version_number=document.versions.count() + 1,
    #             saved_by=document.created_by,
    #         )
    #     return Response(self.get_serializer(document).data, status=status.HTTP_201_CREATED)

    # POST /api/documents/  -> document + version 1 (+ audit via signal), atomically
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.validated_data.pop("saved_by", None)        # not a model field

        # Demo only (DEBUG mode): send header "X-Simulate-Failure: true" to force an
        # error AFTER the document is saved, proving the whole block rolls back
        # (document, its version and the signal's AuditLog entry).
        simulate_failure = settings.DEBUG and request.headers.get("X-Simulate-Failure") == "true"
        try:
            with transaction.atomic():
                document = serializer.save()                    # post_save signal -> AuditLog
                if simulate_failure:
                    raise RuntimeError("Simulated failure after the document was saved")
                DocumentVersion.objects.create(
                    document=document,
                    content=document.content,
                    version_number=document.versions.count() + 1,
                    saved_by=document.created_by,
                )
        except RuntimeError as exc:
            return Response(
                {"detail": f"{exc}. Transaction rolled back: no document, version or audit log was saved."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        return Response(self.get_serializer(document).data, status=status.HTTP_201_CREATED)

    # PUT /api/documents/{id}/  -> update + new version (+ audit via signal), atomically
    def update(self, request, *args, **kwargs):
        with transaction.atomic():
            # Row lock: a concurrent save waits, so version numbers can't collide.
            document = get_object_or_404(Document.objects.select_for_update(), pk=kwargs["pk"])
            serializer = self.get_serializer(document, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            saved_by = serializer.validated_data.pop("saved_by")
            document._actor = saved_by                          # used by the signal
            document = serializer.save()
            DocumentVersion.objects.create(
                document=document,
                content=document.content,
                version_number=document.versions.count() + 1,
                saved_by=saved_by,
            )
        return Response(self.get_serializer(document).data)

    # GET /api/documents/{id}/versions/
    @action(detail=True, methods=["get"])
    def versions(self, request, pk=None):
        document = self.get_object()
        qs = (
            DocumentVersion.objects.filter(document=document)   # FK reverse lookup
            .select_related("saved_by")
            .order_by("version_number")
        )
        if since := request.query_params.get("from_version"):
            if not since.isdigit():
                raise ValidationError({"from_version": "Must be a positive integer."})
            qs = qs.filter(version_number__gte=int(since))
        return Response(DocumentVersionSerializer(qs, many=True).data)

    # GET /api/documents/{id}/stats/
    @action(detail=True, methods=["get"])
    def stats(self, request, pk=None):
        document = self.get_object()
        counts = Document.objects.filter(pk=document.pk).aggregate(
            version_count=Count("versions", distinct=True),
            comment_count=Count("comments", distinct=True),
        )
        # values_list() because only the user IDs are needed
        editor_ids = document.versions.exclude(saved_by=None).values_list("saved_by_id", flat=True)
        commenter_ids = document.comments.exclude(author=None).values_list("author_id", flat=True)
        contributors = set(editor_ids) | set(commenter_ids)
        return Response({
            "document": str(document.id),
            "title": document.title,
            **counts,
            "contributor_count": len(contributors),
        })

    # POST /api/documents/{id}/tags/
    @action(detail=True, methods=["post"])
    def tags(self, request, pk=None):
        document = self.get_object()
        serializer = AddTagsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        names = serializer.validated_data["tags"]

        tags = list(Tag.objects.filter(name__in=names))
        missing = set(names) - {t.name for t in tags}
        if missing:
            raise NotFound(f"Tag(s) not found: {', '.join(sorted(missing))}. "
                           "Create them first with POST /api/tags/.")
        with transaction.atomic():
            document.tags.add(*tags)                            # ManyToMany .add()
            AuditLog.objects.create(
                actor=None, action=AuditLog.Action.TAGS_ADDED,
                model_name="Document", object_id=str(document.id),
            )
        current = list(document.tags.order_by("name").values_list("name", flat=True))
        return Response({"document": str(document.id), "tags": current})


# ------------------------------------------------------------- Comments (2)
class CommentViewSet(viewsets.ModelViewSet):
    serializer_class = CommentSerializer
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        qs = Comment.objects.select_related("author", "document").prefetch_related("replies__author")
        if self.action != "list":
            return qs
        doc_id = self.request.query_params.get("document")
        if not doc_id:
            raise ValidationError({"document": "Query parameter ?document=<id> is required."})
        document = get_or_404(Document, doc_id, "Document")      # explicit DoesNotExist
        qs = qs.filter(document=document, parent__isnull=True)   # top level; replies nest
        if author := self.request.query_params.get("author"):
            qs = qs.filter(author_id=parse_uuid(author, "author"))
        return qs.order_by("created_at")

    def perform_create(self, serializer):
        with transaction.atomic():
            comment = serializer.save()
            AuditLog.objects.create(
                actor=comment.author, action=AuditLog.Action.COMMENTED,
                model_name="Comment", object_id=str(comment.id),
            )


# ------------------------------------------------------- Tags & Audit (2)
class TagViewSet(viewsets.ModelViewSet):
    serializer_class = TagSerializer
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        qs = Tag.objects.annotate(document_count=Count("documents")).order_by("name")
        if search := self.request.query_params.get("search"):
            qs = qs.filter(name__icontains=search)
        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                tag = serializer.save()
        except IntegrityError:
            raise Conflict(f"Tag '{serializer.validated_data['name']}' already exists.")
        return Response(self.get_serializer(tag).data, status=status.HTTP_201_CREATED)


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AuditLogSerializer

    def get_queryset(self):
        qs = AuditLog.objects.select_related("actor").order_by("-timestamp")
        p = self.request.query_params
        if actor := p.get("actor"):
            qs = qs.filter(actor_id=parse_uuid(actor, "actor"))
        date_from = parse_date_param(p["from"], "from") if p.get("from") else None
        date_to = parse_date_param(p["to"], "to") if p.get("to") else None
        if date_from and date_to and date_from > date_to:
            raise ValidationError({"from": "'from' must be on or before 'to'."})
        if date_from:
            qs = qs.filter(timestamp__date__gte=date_from)
        if date_to:
            qs = qs.filter(timestamp__date__lte=date_to)
        if model := p.get("model_name"):
            qs = qs.filter(model_name__iexact=model)
        if act := p.get("action"):
            qs = qs.filter(action__in=[a.strip() for a in act.split(",")])
        return qs