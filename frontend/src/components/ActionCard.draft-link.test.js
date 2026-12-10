import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ActionCard from '@/components/ActionCard';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

describe('ActionCard draft_link rendering', () => {
  it('renders a link-button that routes to the minutes detail page', () => {
    render(
      <MemoryRouter>
        <ActionCard
          card={{
            id: 'ac_draft_1',
            type: 'draft_link',
            data: {
              minutes_id: 'min_abc123',
              url: '/minutes/min_abc123',
              headline: 'Your Q3 minutes draft is ready',
              summary: 'Meeting on Oct 5 with 12 assets reviewed',
            },
            status: 'pending',
          }}
        />
      </MemoryRouter>
    );

    const btn = screen.getByTestId('draft-link-button');
    expect(btn).toBeInTheDocument();
    expect(btn.textContent).toMatch(/review \u0026 approve draft/i);

    const link = btn.closest('a');
    expect(link).toHaveAttribute('href', '/minutes/min_abc123');
  });

  it('falls back to /minutes/<minutes_id> when url is absent', () => {
    render(
      <MemoryRouter>
        <ActionCard
          card={{
            id: 'ac_draft_2',
            type: 'draft_link',
            data: {
              minutes_id: 'min_fallback',
              headline: 'Draft ready',
              summary: 'Summary text',
            },
            status: 'pending',
          }}
        />
      </MemoryRouter>
    );

    const link = screen.getByTestId('draft-link-button').closest('a');
    expect(link).toHaveAttribute('href', '/minutes/min_fallback');
  });

  it('does NOT render approve/edit/discard buttons for draft_link', () => {
    render(
      <MemoryRouter>
        <ActionCard
          card={{
            id: 'ac_draft_3',
            type: 'draft_link',
            data: {
              minutes_id: 'min_xyz',
              url: '/minutes/min_xyz',
              headline: 'Draft',
              summary: '',
            },
            status: 'pending',
          }}
        />
      </MemoryRouter>
    );

    expect(screen.queryByTestId('action-confirm')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /edit/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /discard/i })).not.toBeInTheDocument();
  });

  it('displays headline as title and summary in data section', () => {
    render(
      <MemoryRouter>
        <ActionCard
          card={{
            id: 'ac_draft_4',
            type: 'draft_link',
            data: {
              minutes_id: 'min_q3',
              url: '/minutes/min_q3',
              headline: 'Your Q3 minutes draft is ready',
              summary: 'One-glance summary line',
            },
            status: 'pending',
          }}
        />
      </MemoryRouter>
    );

    expect(screen.getByText('Your Q3 minutes draft is ready')).toBeInTheDocument();
    expect(screen.getByText('One-glance summary line')).toBeInTheDocument();
  });
});
