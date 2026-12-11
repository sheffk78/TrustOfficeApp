import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import ActionCard from '@/components/ActionCard';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

describe('ActionCard guided_asset rendering', () => {
  const baseCard = {
    id: 'ac_ga_1',
    type: 'guided_asset',
    data: {
      asset_id: 'asset_vanguard_1',
      description: 'Vanguard Brokerage Account',
      value: 312000,
      value_date: '2026-03-15',
      provenance: 'app_verified',
      asset_progress: { state: 'ASSET_WALK', index: 3, total: 12, label: 'Asset 3 of 12' },
    },
    status: 'pending',
  };

  it('renders asset description verbatim', () => {
    render(
      <MemoryRouter>
        <ActionCard card={baseCard} />
      </MemoryRouter>
    );
    expect(screen.getByTestId('asset-description')).toHaveTextContent('Vanguard Brokerage Account');
  });

  it('renders last value and as-of date', () => {
    render(
      <MemoryRouter>
        <ActionCard card={baseCard} />
      </MemoryRouter>
    );
    expect(screen.getByTestId('asset-value')).toHaveTextContent('$312,000');
    expect(screen.getByTestId('asset-value-date')).toHaveTextContent('as of 2026-03-15');
  });

  it('renders app_verified provenance tag', () => {
    render(
      <MemoryRouter>
        <ActionCard card={baseCard} />
      </MemoryRouter>
    );
    expect(screen.getByTestId('asset-provenance')).toHaveTextContent('From your records');
  });

  it('renders user_stated provenance tag', () => {
    render(
      <MemoryRouter>
        <ActionCard
          card={{
            ...baseCard,
            data: { ...baseCard.data, provenance: 'user_stated' },
          }}
        />
      </MemoryRouter>
    );
    expect(screen.getByTestId('asset-provenance')).toHaveTextContent('Per trustee statement');
  });

  it('renders progress label and index/total', () => {
    render(
      <MemoryRouter>
        <ActionCard card={baseCard} />
      </MemoryRouter>
    );
    expect(screen.getByTestId('asset-progress')).toHaveTextContent('Asset 3 of 12');
  });

  it('renders chip row and calls onSendMessage with correct payloads', () => {
    const onSendMessage = jest.fn();
    render(
      <MemoryRouter>
        <ActionCard card={baseCard} onSendMessage={onSendMessage} />
      </MemoryRouter>
    );

    const chips = screen.getByTestId('asset-chips');
    expect(chips).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('asset-chip-confirm'));
    expect(onSendMessage).toHaveBeenCalledWith('Confirm');

    fireEvent.click(screen.getByTestId('asset-chip-update-value'));
    expect(onSendMessage).toHaveBeenCalledWith('Update value');

    fireEvent.click(screen.getByTestId('asset-chip-disposed'));
    expect(onSendMessage).toHaveBeenCalledWith('Disposed');

    fireEvent.click(screen.getByTestId('asset-chip-exclude-from-minutes'));
    expect(onSendMessage).toHaveBeenCalledWith('Exclude from minutes');
  });

  it('tolerates absence of asset_progress (P1 backward compat)', () => {
    render(
      <MemoryRouter>
        <ActionCard
          card={{
            ...baseCard,
            data: {
              ...baseCard.data,
              asset_progress: undefined,
            },
          }}
        />
      </MemoryRouter>
    );
    expect(screen.queryByTestId('asset-progress')).not.toBeInTheDocument();
    expect(screen.getByTestId('asset-description')).toBeInTheDocument();
  });

  it('tolerates absence of provenance', () => {
    render(
      <MemoryRouter>
        <ActionCard
          card={{
            ...baseCard,
            data: {
              ...baseCard.data,
              provenance: undefined,
            },
          }}
        />
      </MemoryRouter>
    );
    expect(screen.queryByTestId('asset-provenance')).not.toBeInTheDocument();
  });
});

describe('ActionCard guided_minutes_batch_confirm rendering', () => {
  const batchCard = {
    id: 'ac_bc_1',
    type: 'guided_minutes_batch_confirm',
    data: {
      count: 8,
      total_value: 480000,
      asset_ids: ['a1', 'a2', 'a3', 'a4', 'a5', 'a6', 'a7', 'a8'],
      asset_progress: { state: 'ASSET_WALK', index: 12, total: 12, label: 'Asset 12 of 12' },
    },
    status: 'pending',
  };

  it('renders batch summary with count and total value', () => {
    render(
      <MemoryRouter>
        <ActionCard card={batchCard} />
      </MemoryRouter>
    );
    expect(screen.getByTestId('batch-summary')).toHaveTextContent('8 assets unchanged from last quarter');
    expect(screen.getByTestId('batch-summary')).toHaveTextContent('$480,000');
  });

  it('renders progress line when asset_progress is present', () => {
    render(
      <MemoryRouter>
        <ActionCard card={batchCard} />
      </MemoryRouter>
    );
    expect(screen.getByTestId('batch-progress')).toHaveTextContent('Asset 12 of 12');
  });

  it('calls onSendMessage with "Confirm all unchanged" when button clicked', () => {
    const onSendMessage = jest.fn();
    render(
      <MemoryRouter>
        <ActionCard card={batchCard} onSendMessage={onSendMessage} />
      </MemoryRouter>
    );
    fireEvent.click(screen.getByTestId('batch-confirm-button'));
    expect(onSendMessage).toHaveBeenCalledWith('Confirm all unchanged');
  });

  it('uses gold styling on the confirm button', () => {
    render(
      <MemoryRouter>
        <ActionCard card={batchCard} />
      </MemoryRouter>
    );
    const btn = screen.getByTestId('batch-confirm-button');
    expect(btn.className).toContain('bg-gold');
    expect(btn.className).toContain('text-navy');
  });
});