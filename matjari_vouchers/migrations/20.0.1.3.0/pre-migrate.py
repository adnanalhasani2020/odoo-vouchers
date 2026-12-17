def migrate(cr, version):
    # Existing development data may have consent-only "accepted" requests.
    # Preserve requests, revision, audit and cancellation history; no accounting write.
    cr.execute("""
        UPDATE matjari_voucher_request
           SET state = 'confirmed'
         WHERE state = 'accepted' AND payment_id IS NULL
    """)
