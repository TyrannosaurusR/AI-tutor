from django.contrib import admin

from .models import (
    Concept,
    ConceptEdge,
    Document,
    Exercise,
    LearnerState,
    Lesson,
    Section,
)


class SectionInline(admin.TabularInline):
    model = Section
    extra = 0
    fields = ("order", "title", "page_start", "page_end", "token_estimate")
    readonly_fields = fields
    can_delete = False
    show_change_link = True


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("name", "course", "n_pages", "char_count", "is_scanned", "analyzed_at")
    list_filter = ("course",)
    search_fields = ("name", "source_path", "course")
    inlines = [SectionInline]


@admin.register(Section)
class SectionAdmin(admin.ModelAdmin):
    list_display = ("__str__", "document", "page_start", "page_end", "token_estimate")
    list_filter = ("document",)
    search_fields = ("title", "text")


class EdgeOutInline(admin.TabularInline):
    model = ConceptEdge
    fk_name = "to_concept"
    extra = 0
    verbose_name = "先備概念（須先學）"
    verbose_name_plural = "先備概念（須先學）"


@admin.register(Concept)
class ConceptAdmin(admin.ModelAdmin):
    list_display = ("name", "document", "difficulty", "order")
    list_filter = ("document", "difficulty")
    search_fields = ("name", "summary")
    filter_horizontal = ("sections",)
    inlines = [EdgeOutInline]


@admin.register(ConceptEdge)
class ConceptEdgeAdmin(admin.ModelAdmin):
    list_display = ("from_concept", "to_concept")
    list_filter = ("from_concept__document",)


@admin.register(Lesson)
class LessonAdmin(admin.ModelAdmin):
    list_display = ("__str__", "document", "order")
    list_filter = ("document",)
    filter_horizontal = ("concepts",)


@admin.register(Exercise)
class ExerciseAdmin(admin.ModelAdmin):
    list_display = ("number", "chapter", "kind", "document", "page")
    list_filter = ("document", "kind", "chapter")
    search_fields = ("number", "chapter", "statement")


@admin.register(LearnerState)
class LearnerStateAdmin(admin.ModelAdmin):
    list_display = ("concept", "status", "mastery", "last_reviewed", "review_due")
    list_filter = ("status", "concept__document")
    search_fields = ("concept__name",)
