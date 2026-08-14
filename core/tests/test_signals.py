import uuid
from unittest.mock import patch

import pytest

from core.models import InputFile, Operation
from core.signals import (
    _distinct_id_for_operation,
    _module_from_task_name,
    _on_task_failure,
    _on_task_postrun,
    _on_task_prerun,
    _task_start_times,
)

pytestmark = pytest.mark.django_db


def _make_operation(with_user=None, file_count=2):
    operation = Operation.objects.create(
        type=Operation.TYPE_MERGE, user=with_user
    )
    for i in range(file_count):
        InputFile.objects.create(
            operation=operation,
            original_filename=f'f{i}.pdf',
            storage_path=f'/tmp/f{i}.pdf',
            order_index=i,
        )
    return operation


class FakeTask:
    def __init__(self, name):
        self.name = name


def test_module_from_task_name():
    assert _module_from_task_name('merge.tasks.merge_pdfs') == 'merge'
    assert _module_from_task_name('protect.tasks.encrypt_pdf') == 'protect'
    assert _module_from_task_name('') == 'unknown'
    assert _module_from_task_name(None) == 'unknown'


class TestDistinctIdForOperation:
    def test_anonymous_operation_uses_synthetic_id(self):
        operation = _make_operation(with_user=None)
        distinct_id, resolved = _distinct_id_for_operation(operation.id)
        assert distinct_id == f'anonymous-operation-{operation.id}'
        assert resolved.id == operation.id

    def test_unknown_operation_id_does_not_raise(self):
        # spec 2.13 : jamais d'exception cote analytics ne doit
        # perturber le traitement PDF reel.
        distinct_id, resolved = _distinct_id_for_operation(uuid.uuid4())
        assert distinct_id.startswith('anonymous-operation-')
        assert resolved is None

    def test_malformed_operation_id_does_not_raise(self):
        distinct_id, resolved = _distinct_id_for_operation('not-a-uuid')
        assert distinct_id == 'anonymous-operation-not-a-uuid'
        assert resolved is None


class TestOnTaskPrerun:
    @patch('core.signals.capture')
    def test_captures_operation_started_with_file_count(self, mock_capture):
        operation = _make_operation(file_count=3)
        task = FakeTask('merge.tasks.merge_pdfs')

        _on_task_prerun(
            task_id='task-1', task=task, args=[str(operation.id)]
        )

        mock_capture.assert_called_once()
        distinct_id, event, props = mock_capture.call_args[0]
        assert event == 'operation_started'
        assert props['module'] == 'merge'
        assert props['operation_id'] == str(operation.id)
        assert props['file_count'] == 3

    @patch('core.signals.capture')
    def test_excluded_task_never_captured(self, mock_capture):
        task = FakeTask('core.tasks.purge_expired_operations')
        _on_task_prerun(task_id='task-2', task=task, args=[])
        mock_capture.assert_not_called()

    @patch('core.signals.capture')
    def test_missing_operation_id_never_captured(self, mock_capture):
        task = FakeTask('merge.tasks.merge_pdfs')
        _on_task_prerun(task_id='task-3', task=task, args=[])
        mock_capture.assert_not_called()

    @patch('core.signals.capture')
    def test_records_start_time_for_duration_measurement(self, mock_capture):
        operation = _make_operation()
        task = FakeTask('merge.tasks.merge_pdfs')
        _on_task_prerun(
            task_id='task-4', task=task, args=[str(operation.id)]
        )
        assert 'task-4' in _task_start_times
        _task_start_times.pop('task-4', None)


class TestOnTaskPostrun:
    @patch('core.signals.capture')
    def test_captures_success_with_duration(self, mock_capture):
        operation = _make_operation()
        task = FakeTask('merge.tasks.merge_pdfs')
        _task_start_times['task-5'] = 0.0  # force une duree mesurable

        _on_task_postrun(
            task_id='task-5',
            task=task,
            args=[str(operation.id)],
            state='SUCCESS',
        )

        distinct_id, event, props = mock_capture.call_args[0]
        assert event == 'operation_completed'
        assert props['status'] == 'success'
        assert props['duration_seconds'] is not None
        assert props['duration_seconds'] >= 0
        # Consomme (pop) l'horodatage : ne doit plus etre present.
        assert 'task-5' not in _task_start_times

    @patch('core.signals.capture')
    def test_captures_failure_state_as_failed(self, mock_capture):
        operation = _make_operation()
        task = FakeTask('merge.tasks.merge_pdfs')

        _on_task_postrun(
            task_id='task-6',
            task=task,
            args=[str(operation.id)],
            state='FAILURE',
        )

        _, event, props = mock_capture.call_args[0]
        assert props['status'] == 'failed'

    @patch('core.signals.capture')
    def test_excluded_task_never_captured(self, mock_capture):
        task = FakeTask('core.tasks.purge_expired_operations')
        _on_task_postrun(
            task_id='task-7', task=task, args=[], state='SUCCESS'
        )
        mock_capture.assert_not_called()

    @patch('core.signals.capture')
    def test_duration_none_when_start_time_unknown(self, mock_capture):
        # Le prerun n'a jamais ete observe pour cette tache (ex. crash
        # tres precoce du worker) : ne doit pas lever d'exception.
        operation = _make_operation()
        task = FakeTask('merge.tasks.merge_pdfs')
        _on_task_postrun(
            task_id='task-never-seen',
            task=task,
            args=[str(operation.id)],
            state='SUCCESS',
        )
        _, _, props = mock_capture.call_args[0]
        assert props['duration_seconds'] is None


class TestOnTaskFailure:
    @patch('core.signals.capture')
    def test_captures_error_detail(self, mock_capture):
        operation = _make_operation()
        task = FakeTask('merge.tasks.merge_pdfs')

        _on_task_failure(
            sender=task,
            task_id='task-8',
            args=[str(operation.id)],
            exception=ValueError('boom'),
        )

        _, event, props = mock_capture.call_args[0]
        assert event == 'operation_failed_detail'
        assert props['error'] == 'boom'
        assert props['module'] == 'merge'

    @patch('core.signals.capture')
    def test_excluded_task_never_captured(self, mock_capture):
        task = FakeTask('core.tasks.purge_expired_operations')
        _on_task_failure(
            sender=task, task_id='task-9', args=[], exception=Exception()
        )
        mock_capture.assert_not_called()


class TestRealCelerySignalWiring:
    """
    Contrairement au reste de la suite (qui appelle les fonctions de
    tache directement, jamais .delay(), conformement a la regle du
    projet sur les tests en direct), ce test utilise
    `task.apply(...)` : seul ce chemin declenche reellement les signaux
    Celery task_prerun/task_postrun (le mecanisme centralise lui-meme,
    core/signals.py), qu'un appel direct de fonction ne declenche
    jamais. .apply() reste une execution locale et synchrone (pas de
    passage par le vrai broker Redis), donc conforme a l'esprit de la
    regle - seul .delay() (mise en file reelle) est proscrit.
    """

    @patch('core.signals.capture')
    def test_merge_task_apply_fires_started_and_completed_events(
        self, mock_capture
    ):
        from merge.tasks import merge_pdfs
        from merge.tests.test_tasks import add_input_file, make_operation

        operation = make_operation()
        add_input_file(operation, 'a.pdf', _minimal_pdf_bytes(), 0)
        add_input_file(operation, 'b.pdf', _minimal_pdf_bytes(), 1)

        result = merge_pdfs.apply(args=[str(operation.id)])
        assert result.successful()

        events = [call.args[1] for call in mock_capture.call_args_list]
        assert 'operation_started' in events
        assert 'operation_completed' in events

        completed_props = next(
            call.args[2]
            for call in mock_capture.call_args_list
            if call.args[1] == 'operation_completed'
        )
        assert completed_props['status'] == 'success'
        assert completed_props['module'] == 'merge'


def _minimal_pdf_bytes():
    from reportlab.pdfgen import canvas
    import io

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(595, 842))
    c.drawString(72, 700, 'signal wiring test')
    c.save()
    buf.seek(0)
    return buf.read()
