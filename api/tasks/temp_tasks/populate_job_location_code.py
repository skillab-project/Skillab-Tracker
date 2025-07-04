from api.models import Job


Job.objects.filter(source="jobbguru").update(location_code="SE")
Job.objects.filter(source="jobbguru.se").update(location_code="SE")
Job.objects.filter(source="jobbland").update(location_code="SE")
Job.objects.filter(source="jobbland.se").update(location_code="SE")
Job.objects.filter(source="jobmedic").update(location_code="UK")
Job.objects.filter(source="jobmedic.co.uk").update(location_code="UK")
Job.objects.filter(source="jobs.de").update(location_code="DE")
Job.objects.filter(source="kariera.gr").update(location_code="EL")
Job.objects.filter(source="kariera.fr").update(location_code="FR")
Job.objects.filter(source="lesjeudis").update(location_code="FR")
Job.objects.filter(source="lesjeudis.com").update(location_code="FR")
