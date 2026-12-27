"""Traveler-owned, explicitly confirmed destination history."""

from datetime import date

from django.db.models import Avg, Count
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .business import MUNICIPALITY_CODE, local_destinations
from .models import Destination, DestinationVisit
from .views import destination_payload, read_body, tourist_required


def visit_payload(visit, destination):
    return {**destination_payload(destination), 'destination_id': destination.pk,
            'visited_on': visit.visited_on.isoformat(), 'recorded_at': visit.updated_at.isoformat()}


@require_http_methods(['GET', 'POST'])
@tourist_required
def visits(request):
    if request.method == 'GET':
        history = list(DestinationVisit.objects.filter(owner=request.user, destination__municipality_code=MUNICIPALITY_CODE))
        records = {item.pk: item for item in Destination.objects.filter(pk__in=[visit.destination_id for visit in history])
                   .prefetch_related('supporting_photos').annotate(average_rating=Avg('reviews__rating'), review_count=Count('reviews'))}
        return JsonResponse({'visits': [visit_payload(visit, records[visit.destination_id]) for visit in history], 'count': len(history)})

    data = read_body(request)
    if not isinstance(data, dict) or set(data) - {'destination_id', 'visited_on'}:
        return JsonResponse({'error': 'Provide a destination and the date you visited.'}, status=400)
    destination_id = data.get('destination_id')
    if type(destination_id) is not int or not 0 < destination_id < 2 ** 63:
        return JsonResponse({'error': 'Choose a valid destination.'}, status=400)
    try:
        visited_on = date.fromisoformat(data.get('visited_on', timezone.localdate().isoformat()))
        if visited_on > timezone.localdate():
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Choose today or the actual date of an earlier visit.'}, status=400)
    destination = local_destinations(Destination.objects.filter(pk=destination_id, is_active=True, is_verified=True)).first()
    if destination is None:
        return JsonResponse({'error': 'Choose a listed destination within Sergio Osmeña Sr.'}, status=400)
    visit, created = DestinationVisit.objects.update_or_create(owner=request.user, destination=destination,
                                                             defaults={'visited_on': visited_on})
    return JsonResponse({'visit': visit_payload(visit, destination), 'message': 'Visit recorded.'}, status=201 if created else 200)


@require_http_methods(['DELETE'])
@tourist_required
def visit_detail(request, destination_id):
    deleted, _ = DestinationVisit.objects.filter(owner=request.user, destination_id=destination_id).delete()
    if not deleted:
        return JsonResponse({'error': 'No visit was found in your history.'}, status=404)
    return JsonResponse({'message': 'Visit removed from your history.'})
