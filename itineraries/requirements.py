"""Staff-only business requirement uploads, stored outside public media URLs."""

from io import BytesIO
from pathlib import PurePath

from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_http_methods

from .models import BusinessRequirement, Destination
from .views import staff_required


MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
DOCUMENT_TYPES = {'.pdf': 'application/pdf', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                  '.png': 'image/png', '.webp': 'image/webp'}


def payload(document):
    return {'id': document.pk, 'destination_id': document.destination_id, 'title': document.title,
            'kind': document.kind, 'filename': document.filename, 'size': document.size,
            'uploaded_at': document.uploaded_at.isoformat()}


@require_http_methods(['GET', 'POST'])
@staff_required
def requirements(request, destination_id):
    destination = get_object_or_404(Destination, pk=destination_id)
    if request.method == 'GET':
        return JsonResponse({'requirements': [payload(item) for item in destination.requirements.defer('content')]})
    upload = request.FILES.get('file')
    title, kind = request.POST.get('title', '').strip(), request.POST.get('kind', '')
    if not title or len(title) > 180 or kind not in dict(BusinessRequirement._meta.get_field('kind').choices):
        return JsonResponse({'error': 'Enter a title and choose a requirement type.'}, status=400)
    if not upload or not 0 < upload.size <= MAX_DOCUMENT_BYTES:
        return JsonResponse({'error': 'Choose a PDF or image no larger than 10 MB.'}, status=400)
    filename = PurePath(upload.name.replace('\\', '/')).name[:180]
    extension = PurePath(filename).suffix.lower()
    content_type = DOCUMENT_TYPES.get(extension)
    content = upload.read(MAX_DOCUMENT_BYTES + 1)
    if not content_type or len(content) > MAX_DOCUMENT_BYTES:
        return JsonResponse({'error': 'Use PDF, JPG, PNG, or WebP files no larger than 10 MB.'}, status=400)
    if extension == '.pdf':
        valid = content.startswith(b'%PDF-')
    else:
        from PIL import Image
        try:
            with Image.open(BytesIO(content)) as image:
                valid = image.format == {'.jpg': 'JPEG', '.jpeg': 'JPEG', '.png': 'PNG', '.webp': 'WEBP'}.get(extension)
                image.verify()
        except (OSError, ValueError, Image.DecompressionBombError):
            valid = False
    if not valid:
        return JsonResponse({'error': 'The document contents do not match the chosen file type.'}, status=400)
    document = BusinessRequirement.objects.create(destination=destination, kind=kind, title=title,
        filename=filename, content_type=content_type, content=content, size=len(content), uploaded_by=request.user)
    return JsonResponse({'requirement': payload(document)}, status=201)


@require_http_methods(['GET', 'DELETE'])
@staff_required
def requirement_detail(request, destination_id, requirement_id):
    document = get_object_or_404(BusinessRequirement, pk=requirement_id, destination_id=destination_id)
    if request.method == 'DELETE':
        document.delete()
        return JsonResponse({'message': 'Requirement removed.'})
    response = FileResponse(BytesIO(bytes(document.content)), as_attachment=True,
                            filename=document.filename, content_type=document.content_type)
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
