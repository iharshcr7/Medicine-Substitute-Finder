export const detailFixture = {
  id: 2,
  source_product_id: '1',
  brand_name: 'Augmentin 625 Duo Tablet',
  generic_name: 'Amoxycillin + Clavulanic Acid',
  manufacturer: 'Glaxo SmithKline Pharmaceuticals Ltd',
  dosage_form: 'tablet',
  release_type: 'unspecified',
  pack_size: '10.0 strip',
  is_active: true,
  prescription_required: false,
  ingredients: [
    {
      name: 'Amoxycillin',
      strength_value: '500.0000',
      strength_unit: 'mg',
      denominator_value: null,
      denominator_unit: null,
    },
    {
      name: 'Clavulanic Acid',
      strength_value: '125.0000',
      strength_unit: 'mg',
      denominator_value: null,
      denominator_unit: null,
    },
  ],
  latest_package_price: '223.42',
  currency: 'INR',
  price_effective_date: '2026-12-20',
  price_effective_date_basis: 'ingestion_date',
  price_per_unit: null,
}

export const referenceFixture = {
  id: 2,
  source_product_id: '1',
  brand_name: 'Augmentin 625 Duo Tablet',
  generic_name: 'Amoxycillin + Clavulanic Acid',
  manufacturer: 'Glaxo SmithKline Pharmaceuticals Ltd',
  dosage_form: 'tablet',
  release_type: 'unspecified',
  pack_size: '10.0 strip',
  is_active: true,
  ingredients: detailFixture.ingredients,
}

export const substitutesEmptyFixture = {
  reference_medicine: referenceFixture,
  candidates: [],
  total: 0,
  page: 1,
  page_size: 100,
  total_pages: 0,
  matching_available: true,
  release_type_verified: false,
  excluded_candidates: {},
  methodology: { version: '1.0', fuzzy_matching_used: false },
  limitations: [
    'Catalogue matching does not establish clinical, therapeutic or regulatory equivalence.',
    "The reference medicine has no stated release type ('unspecified'); release-type equivalence cannot be verified, so no candidate can be verified.",
  ],
  warning: 'Catalogue matches only.',
  message: 'No verified substitute found in the current catalogue.',
}

export const priceComparisonWarning =
  'Composition-matched products are catalogue comparisons only. Release-type ' +
  'equivalence is not verified. These results are not medical recommendations ' +
  'or confirmation of clinical equivalence. Consult a registered doctor or ' +
  'pharmacist before considering any medicine change.'

export const priceComparisonFixture = {
  reference_medicine: referenceFixture,
  candidates: [
    {
      id: 3463,
      source_product_id: '3561',
      brand_name: 'Apcil Tablet',
      manufacturer: 'Juggat Pharma',
      dosage_form: 'tablet',
      release_type: 'unspecified',
      pack_size: '10.0 strip',
      package_mrp: '6.98',
      currency: 'INR',
      price_effective_date: '2026-12-20',
      price_effective_date_basis: 'ingestion_date',
      price_per_unit: null,
      price_availability_status: 'available',
      release_type_verified: false,
      comparison_classification: 'composition_match_release_unverified',
      composition: [
        {
          name: 'amoxycillin',
          reference_entries: [detailFixture.ingredients[0]],
          candidate_entries: [detailFixture.ingredients[0]],
          match: true,
        },
        {
          name: 'clavulanic acid',
          reference_entries: [detailFixture.ingredients[1]],
          candidate_entries: [detailFixture.ingredients[1]],
          match: true,
        },
      ],
    },
    {
      id: 4000,
      source_product_id: '4001',
      brand_name: 'No Price Tablet',
      manufacturer: 'Example Pharma',
      dosage_form: 'tablet',
      release_type: 'unspecified',
      pack_size: '5.0 strip',
      package_mrp: null,
      currency: null,
      price_effective_date: null,
      price_effective_date_basis: null,
      price_per_unit: null,
      price_availability_status: 'missing',
      release_type_verified: false,
      comparison_classification: 'composition_match_release_unverified',
      composition: [
        {
          name: 'amoxycillin',
          reference_entries: [detailFixture.ingredients[0]],
          candidate_entries: [detailFixture.ingredients[0]],
          match: true,
        },
      ],
    },
  ],
  total: 2,
  page: 1,
  page_size: 10,
  total_pages: 1,
  matching_available: true,
  release_type_verified: false,
  excluded_candidates: { different_strength: 98 },
  limitations: ['Release-type equivalence is unverified.'],
  warning: priceComparisonWarning,
  message: null,
}
