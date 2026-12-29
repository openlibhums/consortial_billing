from unittest.mock import patch

from django.urls import reverse

from plugins.consortial_billing import models
from plugins.consortial_billing.tests.test_models import TestCaseWithData


class SignupConfirmationTests(TestCaseWithData):

    def setUp(self):
        super().setUp()
        self.client.force_login(self.user_supporter)
        self.data = {
            'name': 'Example & Library',
            'address': '1 Example Road\nLibrary',
            'postal_code': '12345',
            'country': 'BE',
            'size': self.size_small.pk,
            'level': self.level_silver.pk,
            'currency': self.currency_eur.pk,
            'category': 'calculated',
            'ror': 'https://ror.org/012345678',
        }
        fees = patch.object(models.Band, 'calculate_fee', return_value=(1350, ''))
        self.calculate = fees.start()
        self.addCleanup(fees.stop)
        notification = patch('plugins.consortial_billing.notifications.notify.event_signup')
        self.notify = notification.start()
        self.addCleanup(notification.stop)
        self.counts = self.record_counts()

    def record_counts(self):
        return (
            models.Band.objects.count(),
            models.Supporter.objects.count(),
            models.SupporterContact.objects.count(),
        )

    def post(self, action, **values):
        return self.client.post(
            reverse('supporter_signup'),
            {**self.data, **values, action: ''},
            SERVER_NAME=self.press.domain,
        )

    def assert_not_submitted(self):
        self.assertEqual(self.record_counts(), self.counts)
        self.notify.assert_not_called()

    def test_review_and_edit_keep_values_without_writing(self):
        response = self.post('sign_up')
        self.assert_not_submitted()
        self.assertTemplateUsed(response, 'consortial_billing/confirm_signup.html')
        self.assertContains(response, 'Example &amp; Library')
        self.assertContains(response, '12345')
        self.assertContains(response, 'Belgium')
        self.assertContains(response, '1350 EUR')
        self.assertContains(response, 'name="confirm_signup"')
        self.assertContains(response, 'name="edit_signup"')
        response = self.post('edit_signup')
        self.assertTemplateUsed(response, 'consortial_billing/signup.html')
        self.assertContains(response, 'value="Example &amp; Library"')
        self.assertContains(response, 'value="https://ror.org/012345678"')
        self.assertFalse(response.context['supporter_form']['display'].value())
        self.assert_not_submitted()

    def test_invalid_details_do_not_create_a_band(self):
        response = self.post('sign_up', name='')
        self.assertTrue(response.context['supporter_form'].errors)
        self.assert_not_submitted()

    def test_confirm_once_after_review(self):
        self.post('sign_up')
        response = self.post('confirm_signup')
        self.assertTrue(response.context['complete_text'])
        self.assertEqual(self.record_counts(), tuple(n + 1 for n in self.counts))
        supporter = models.Supporter.objects.get(name=self.data['name'])
        self.assertEqual(supporter.band.fee, 1350)
        self.assertFalse(supporter.display)
        self.assertTrue(models.SupporterContact.objects.filter(
            supporter=supporter, account=self.user_supporter,
        ).exists())
        for _ in range(2):
            response = self.post('confirm_signup')
            self.assertTemplateUsed(response, 'consortial_billing/signup.html')
            self.assertEqual(self.record_counts(), tuple(n + 1 for n in self.counts))
        self.notify.assert_called_once()

    def test_changed_fee_requires_another_review(self):
        self.post('sign_up')
        self.calculate.return_value = (1480, '')
        response = self.post('confirm_signup')
        self.assertContains(response, '1480 EUR')
        self.assertTemplateUsed(response, 'consortial_billing/confirm_signup.html')
        self.assert_not_submitted()

    def test_unreviewed_or_changed_details_cannot_submit(self):
        self.post('confirm_signup')
        self.assert_not_submitted()
        self.post('sign_up')
        self.post('confirm_signup', display='on')
        self.assert_not_submitted()
        self.post('edit_signup', display='on')
        self.post('confirm_signup', display='on')
        self.assert_not_submitted()

    def test_contact_failure_rolls_back_supporter_and_band(self):
        self.post('sign_up')
        with patch.object(
            models.SupporterContact.objects, 'get_or_create', side_effect=RuntimeError('test'),
        ):
            with self.assertRaises(RuntimeError):
                self.post('confirm_signup')
        self.assert_not_submitted()

    def test_confirmation_reuses_an_existing_calculated_band(self):
        self.calculate.return_value = (2000, '')
        self.post('sign_up')
        self.assert_not_submitted()
        self.post('confirm_signup')
        supporter = models.Supporter.objects.get(name=self.data['name'])
        self.assertEqual(supporter.band_id, self.band_calc_silver_be_small.pk)
        self.assertEqual(models.Band.objects.count(), self.counts[0])
