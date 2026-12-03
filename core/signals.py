from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from .models import AuditLog, Document

@receiver(pre_save, sender=Document)
def remember_if_new(sender, instance, **kwargs):
    # Django sets _state.adding = False *before* post_save fires,
    # so we capture it here while it's still accurate.
    instance._was_adding = instance._state.adding

@receiver(post_save, sender=Document)
def log_document_save(sender, instance, created, **kwargs):
    is_new = getattr(instance, "_was_adding", created)
    AuditLog.objects.create(
        # The view sets _actor on updates (the person saving); otherwise use created_by.
        actor = getattr(instance, "_actor", None) or instance.created_by,
        action = AuditLog.Action.CREATED if is_new else AuditLog.Action.UPDATED,
        model_name = "Document",
        object_id = str(instance.pk),
    )

