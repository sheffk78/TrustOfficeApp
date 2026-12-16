import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MeetingInfoFields } from '../minutesTemplateForm/MeetingInfoFields';

jest.mock('@/hooks/useLegalFacts', () => ({
  useLegalFacts: () => ({ getFact: () => null, confirmFact: jest.fn(), rejectFact: jest.fn() }),
}));
jest.mock('@/context/AuthContext', () => ({ useAuth: () => ({ selectedTrust: { trust_id: 't1' } }) }));

function renderFields(overrides = {}) {
  const props = {
    formData: { trust_formation_date: '2001-01-01', state: 'Texas', meeting_date: '2026-12-01' },
    setFormData: jest.fn(),
    templateType: 'initial_trustee_meeting',
    trusteesPresent: ['Alice Trustee', 'Bob Trustee'],
    onAddTrustee: jest.fn(),
    onRemoveTrustee: jest.fn(),
    onTrusteeChange: jest.fn(),
    trustEntityLoading: false,
    ...overrides,
  };
  return { props, ...render(<MeetingInfoFields {...props} />) };
}

describe('MeetingInfoFields attendee removal', () => {
  test('names the attendee and requires confirmation without changing trust membership', async () => {
    const { props } = renderFields();
    const remove = screen.getByRole('button', { name: 'Remove Alice Trustee from attendees' });
    expect(remove).toBeInTheDocument();
    fireEvent.click(remove);
    expect(props.onRemoveTrustee).not.toHaveBeenCalled();
    expect(screen.getByRole('alertdialog', { name: 'Remove Alice Trustee from attendees?' })).toBeInTheDocument();
    expect(screen.getByText(/trust membership, roles, and settings are unchanged/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Keep attendee' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    expect(props.onRemoveTrustee).not.toHaveBeenCalled();
    fireEvent.click(remove);
    fireEvent.click(screen.getByRole('button', { name: 'Remove from this meeting' }));
    expect(props.onRemoveTrustee).toHaveBeenCalledTimes(1);
    expect(props.onRemoveTrustee).toHaveBeenCalledWith(0);
  });

  test('retains the sole attendee and add-attendee control', () => {
    renderFields({ trusteesPresent: ['Alice Trustee'] });
    expect(screen.getByDisplayValue('Alice Trustee')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Remove Alice Trustee from attendees' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Add Trustee/i })).toBeInTheDocument();
  });
});
