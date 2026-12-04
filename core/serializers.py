import re

from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from .models import (
    AuditLog, Comment, Document, DocumentVersion, Tag, User, Workspace, WorkspaceMember,
)

Role = WorkspaceMember.Role


class UserSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "first_name", "last_name", "full_name", "email", "phone", "created_at"]

    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}".strip()

    # Custom validation #1
    def validate_email(self, value):
        value = value.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise serializers.ValidationError("Enter a valid email address.")
        return value

    def validate_phone(self, value):
        value = value.strip()
        if not re.fullmatch(r"\+?\d{10,14}", value):
            raise serializers.ValidationError(
                "Phone must be 10-14 digits, optionally starting with '+'."
            )
        return value


class WorkspaceSerializer(serializers.ModelSerializer):
    owner_detail = UserSerializer(source="owner", read_only=True)
    member_count = serializers.SerializerMethodField()

    class Meta:
        model = Workspace
        fields = ["id", "name", "owner", "owner_detail", "is_active", "member_count", "created_at"]

    def get_member_count(self, obj):
        # Uses the annotate() value from the queryset when present (no extra query).
        count = getattr(obj, "member_count", None)
        return count if count is not None else obj.members.count()

    def validate_name(self, value):
        value = value.strip()
        if len(value) < 3:
            raise serializers.ValidationError("Workspace name must be at least 3 characters.")
        return value


class WorkspaceMemberSerializer(serializers.ModelSerializer):
    user_detail = UserSerializer(source="user", read_only=True)
    added_by = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), write_only=True)

    class Meta:
        model = WorkspaceMember
        fields = ["id", "user", "user_detail", "role", "added_by", "joined_at"]
        # Turn off DRF's automatic unique check: duplicates are caught as
        # IntegrityError in the view and returned as 409 Conflict.
        validators = []

    # Custom validation #2 (role-based permission)
    def validate(self, attrs):
        workspace = self.context["workspace"]
        if not workspace.is_active:
            raise serializers.ValidationError("Cannot add members to an inactive workspace.")
        if workspace.role_of(attrs["added_by"]) != Role.ADMIN:
            raise PermissionDenied("Only workspace admins can add members.")
        return attrs


class DocumentVersionSerializer(serializers.ModelSerializer):
    saved_by_name = serializers.SerializerMethodField()

    class Meta:
        model = DocumentVersion
        fields = ["id", "version_number", "content", "saved_by", "saved_by_name", "saved_at"]

    def get_saved_by_name(self, obj):
        return str(obj.saved_by) if obj.saved_by else None


class DocumentSerializer(serializers.ModelSerializer):
    workspace_name = serializers.CharField(source="workspace.name", read_only=True)
    tags = serializers.SlugRelatedField(many=True, read_only=True, slug_field="name")
    latest_version = serializers.SerializerMethodField()
    # Who is saving this edit (required on update). Not a model field.
    saved_by = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(), write_only=True, required=False
    )

    class Meta:
        model = Document
        fields = [
            "id", "title", "content", "workspace", "workspace_name", "created_by",
            "status", "tags", "latest_version", "saved_by", "created_at", "updated_at",
        ]
        extra_kwargs = {"created_by": {"required": True, "allow_null": False}}

    def get_latest_version(self, obj):
        count = getattr(obj, "version_count", None)
        return count if count is not None else obj.versions.count()

    def validate_title(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Title cannot be blank.")
        return value

    # Custom validation #3 (role-based permission + business rules)
    def validate(self, attrs):
        if self.instance is None:                       # CREATE
            workspace, author = attrs["workspace"], attrs["created_by"]
            if not workspace.is_active:
                raise serializers.ValidationError(
                    {"workspace": "Cannot create documents in an inactive workspace."}
                )
            if workspace.role_of(author) not in (Role.ADMIN, Role.EDITOR):
                raise PermissionDenied("Only admins and editors of this workspace can create documents.")
        else:                                           # UPDATE
            doc = self.instance
            if "workspace" in attrs and attrs["workspace"] != doc.workspace:
                raise serializers.ValidationError({"workspace": "A document cannot be moved to another workspace."})
            if "created_by" in attrs and attrs["created_by"] != doc.created_by:
                raise serializers.ValidationError({"created_by": "created_by cannot be changed."})
            saved_by = attrs.get("saved_by")
            if saved_by is None:
                raise serializers.ValidationError({"saved_by": "saved_by is required when updating a document."})
            if doc.workspace.role_of(saved_by) not in (Role.ADMIN, Role.EDITOR):
                raise PermissionDenied("Only admins and editors of this workspace can edit documents.")
        return attrs


class AddTagsSerializer(serializers.Serializer):
    tags = serializers.ListField(child=serializers.CharField(max_length=100), allow_empty=False)

    def validate_tags(self, value):
        names = sorted({t.strip().lower() for t in value if t.strip()})
        if not names:
            raise serializers.ValidationError("Provide at least one non-empty tag name.")
        return names


class CommentSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()
    replies = serializers.SerializerMethodField()

    class Meta:
        model = Comment
        fields = ["id", "document", "author", "author_name", "content", "parent", "replies", "created_at"]
        extra_kwargs = {"author": {"required": True, "allow_null": False}}

    def get_author_name(self, obj):
        return str(obj.author) if obj.author else "[deleted user]"

    def get_replies(self, obj):
        # Recursive: each reply is serialized with this same serializer -> threaded tree.
        return CommentSerializer(obj.replies.all(), many=True, context=self.context).data

    # Custom validation #4
    def validate(self, attrs):
        document, author, parent = attrs["document"], attrs["author"], attrs.get("parent")
        if not attrs["content"].strip():
            raise serializers.ValidationError({"content": "Comment cannot be empty."})
        if parent and parent.document_id != document.id:
            raise serializers.ValidationError({"parent": "A reply must belong to the same document as its parent."})
        if document.workspace.role_of(author) is None:
            raise PermissionDenied("Only members of this workspace can comment.")
        return attrs


class TagSerializer(serializers.ModelSerializer):
    document_count = serializers.SerializerMethodField()

    class Meta:
        model = Tag
        fields = ["id", "name", "document_count"]
        extra_kwargs = {"name": {"validators": []}}   # duplicates -> 409 in the view

    def get_document_count(self, obj):
        count = getattr(obj, "document_count", None)
        return count if count is not None else obj.documents.count()

    def validate_name(self, value):
        value = value.strip().lower()
        if not value:
            raise serializers.ValidationError("Tag name cannot be blank.")
        return value


class AuditLogSerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = ["id", "actor", "actor_name", "action", "model_name", "object_id", "timestamp"]

    def get_actor_name(self, obj):
        return str(obj.actor) if obj.actor else None