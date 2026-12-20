# How to open each MyEtisalat screen

Read from the app's `DeeplinkRegistry.kt` on `Production` with Codesoul (`deeplink`, 327 entries: 324 written as text, 3 as constants; 318 distinct ids ignoring case). Nothing was run on a device for this list. The method itself is proven (spec item 4).

## The command

```bash
adb shell am start -W -n com.etisalat/com.etisalat.view.splash.SplashActivity \
  -a android.intent.action.VIEW -d 'https://app.eand.com.eg/?appScreen=<Screen id>'
```

- The app must be installed, **logged in** and not on the lock screen.
- The id is looked up without regard to case.
- Accepted hosts: `app.eand.com.eg`, `app.etisalat.eg`, `app.etisalat.com.eg`, `myeand.go.link`. Any other host goes to Home.
- Only send it to a test backend, or to a production one only for screens that need no taps (Strata's safety rule).

## What can stop a screen from opening

- **Eligible** is the customer type the line must have (PREPAID, POSTPAID, FAMILY, HARLEY, DEFAULT; `all` = any). A line of another type is refused.
- **Flag** is a Remote Config key that must be on.
- **Fixed extras** are added by the app itself; you do not send them.
- Screens that need an id of something (a product, a biller, an offer) take it as a query parameter: the app's own link for a marketplace product is `...?appScreen=MarketplaceProductDetails&extra=<productId>`. Other screens of this kind (`specificFawryBiller`, `specificNFCFawryBiller`, `offerDetails`, `waffarhaOfferDetails`) are likely to need the same, but I have not checked what each one reads.
- Several ids share one screen with different extras (for example 6 of the Cash routing ids open `CashRoutingFlutterActivity`); each id is its own row.

## All screens

| `10xcharge_youtube` | TitanRechargeLandingActivity | DEFAULT | "Titan_Enable" |  |
| `AccountHistory` | AccountHistoryActivity | all |  |  |
| `addMember` | AddRemoveMemberActivity | all |  |  |
| `AddPreferredNumber` | AddPreferredNumberActivity | all |  |  |
| `addressesHome` | AddressHostActivity | all |  | "address_destination", "address_home" |
| `addressesMap` | AddressHostActivity | all |  | "address_destination", "address_map" |
| `addressManagement` | AddressHostActivity | all |  | "address_destination", "address_manage" |
| `adminToolScreen` | AdminToolActivity | all |  |  |
| `adsl` | ADSLServicesLandingActivity | all |  |  |
| `adslBuyAddons` | NewBuyAddonsActivity | all |  |  |
| `AdslBuyExtra` | NewBuyAddonsActivity | all |  |  |
| `ADSLTracking` | ADSLTrackingActivity | all |  |  |
| `advisor` | PenguinActivity | all |  | "PENGUIN_REQUEST_TYPE", "PENGUIN_REQUEST_TYPE_ADVISOR" |
| `ahlyWheel` | GeneralOfferActivity | all | "fifa_spin_the_wheel_enable" | "generalOfferScreenId", "ahlyWheel" |
| `AkwaKart` | AkwaKartLandingActivity | PREPAID |  |  |
| `amenli` | AminleInsurancesActivity | all |  |  |
| `Anniversary` | HattrickPostRamadanActivity | all | "Hattrick_Anniversary_Enable" |  |
| `apolloEnt` | EntertainmentServicesActivity | POSTPAID, FAMILY |  |  |
| `avengers` | AvengersOfferActivity | all | "Avengers_Enable" |  |
| `Azan` | AzanBottomSheetFragment | all |  |  |
| `balancedispute` | AccountHistoryActivity | all |  | "SCREEN_TYPE", "DISPUTE" |
| `BalanceTransfer` | BalanceTransferActivity | all |  |  |
| `bankToWallet` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "bankToWallet" |
| `BenefitesDownloadFestival` | DownloadFestivalHistoryActivity | DEFAULT |  |  |
| `Benefits` | MainActivity | all |  | "tab_id", "3" |
| `BillDetails` | BillChartsActivity | POSTPAID, FAMILY |  |  |
| `bills_payments` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "bills_payments" |
| `blackFridayGame` | BlackFridayGameActivity | all |  |  |
| `blackFridayGifts` | BlackFridayGiftsActivity | all |  |  |
| `blackFridayRiddles` | EshopRiddlesActivity | all | "Eshop_Riddles_Enable" |  |
| `blackFridayScratch` | BlackFridayScratchActivity | all |  |  |
| `BTS_COINS` | BtsActivity | all | "BTS_Coins_Enable" | "extra", "BTS_COINS_TAB" |
| `BTS_TELECOM` | BtsActivity | all | "BTS_TELECOM_Enable" | "extra", "BTS_TELECOM_OFFERS_TAB" |
| `btsCoins` | GeneralOfferActivity | all | "NEW_BTS_Coins_Enable" | "generalOfferScreenId", "btsCoins" |
| `BtsGifts` | OffersActivity | all | "bts_gifts_enable" | "offerScreenId", "btsGiftsRecharge" |
| `btsRecharge` | GeneralOfferActivity | all | "BTS_Recharge_Enable" | "generalOfferScreenId", "btsRecharge" |
| `BuyNewLine` | BuyNewLineActivity | all |  |  |
| `call_id` | FixedLandLineServicesActivity | all |  |  |
| `call_waiting` | FixedLandLineServicesActivity | all |  |  |
| `callfilter` | CallFilterActivity | all |  |  |
| `callReports` | TopTenActivity | POSTPAID, FAMILY |  |  |
| `callSignature` | CallSignatureActivity | all |  |  |
| `calltone` | CallTonesHomeActivity | all |  |  |
| `callUs` | CallUsActivity | all |  |  |
| `Cardano` | CardanoOfferActivity | PREPAID, HARLEY | "Cardano_Enable" |  |
| `carts` | CartsActivity | all |  |  |
| `cash` | CashRoutingFlutterActivity | all |  | "module", "cash" |
| `cash` | CashRoutingFlutterActivity | all |  | "module", "cash" |
| `cashOut` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "cashOut" |
| `CashPayBillOptions` | CashPayBillOptionsActivity | PREPAID, HARLEY |  |  |
| `cashPurchase` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "cashPurchase" |
| `CashRouting` | CashRoutingFlutterActivity | all |  | "module", "cash" |
| `casinoIdentifier` | CasinoActivity | all | "EtisalatCasino_Enable" |  |
| `CCPaymentHistory` | CreditCardPaymentHistoryActivity | all |  |  |
| `changeBundle` | MobileInternetActivity | all |  |  |
| `chatOnApp` | ChatbotActivity | all |  |  |
| `chatWebView` | ChatWebViewActivity | all | "CHAT_WEB_VIEW_ENABLE" |  |
| `checkMyLines` | NationalIdActivity | all |  |  |
| `CNUMOffer` | GeneralOfferActivity | all | "CNUM_Enable" | "generalOfferScreenId", "CNUMOffer" |
| `Constants.ADD_MEMBER` | AddChildActivity | all |  |  |
| `Constants.PIXEL_UPGRADE_MY_BUNDLE` | PixelActivity | all |  |  |
| `Constants.SAYTARA_SCREEN_ID` | HekayaModuleActivity | all |  | Constants.HEKAYA_MODULE_SCREEN_ID, Constants.SAYTARA_SCREEN_ID |
| `contact` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "contact" |
| `contact` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "/contact" |
| `contact` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "contact" |
| `corvette` | CorvetteLandingActivity | all | "Corvette_Enable" |  |
| `corvetteSpin` | BtsWheelActivity | PREPAID, HARLEY |  |  |
| `COUPE` | HattrickActivity | all | "COUPE_ENABLE" |  |
| `coupe_coins` | HattrickActivity | all |  | "extra", "COUPE_COINS" |
| `coupe_offers` | HattrickActivity | all |  | "extra", "TELECOM_OFFERS" |
| `creditLimit` | ChangeCreditLimitActivity | all |  |  |
| `dahab_misr` | CashRoutingFlutterActivity | all |  | "extra", "dahab_misr" |
| `dailyTarget` | DailyTargetActivity | all | "Daily_Target_Click_Enable" |  |
| `dam` | DamActivity | DEFAULT | "Dam_Enable" |  |
| `DCB` | EntertainmentDcbActivity | all | "DCB_SERVICES_ENABLE" |  |
| `DCB_NEW` | EntertainmentsMainActivity | all | "Amazon_SERVICES_ENABLE" |  |
| `DenyOwnership` | VerifayYourIdentityActivity | all |  |  |
| `detector` | PenguinActivity | all |  | "PENGUIN_REQUEST_TYPE", "PENGUIN_REQUEST_TYPE_DETECTOR" |
| `digitalIncentive` | DigitalIncentivesActivity | all |  |  |
| `disney` | DisneyGiftActivity | POSTPAID, DEFAULT |  |  |
| `divertCalls` | CallDivertActivity | all |  |  |
| `donations` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "donations" |
| `duettoCoins` | GeneralOfferActivity | all |  | "generalOfferScreenId", "duettoPreRamadan"; "tabId", "coinsOffersFragment" |
| `duettoRamadanCoins` | GeneralOfferActivity | all | "DUETTO_RAMADAN_Enable" | "generalOfferScreenId", "duettoRamadan"; "tabId", "coinsOffersFragment" |
| `duettoRamadanRecharge` | GeneralOfferActivity | all | "DUETTO_RAMADAN_Enable" | "generalOfferScreenId", "duettoRamadan"; "tabId", "duettoRamadanRechargeFragment" |
| `duettoRecharge` | GeneralOfferActivity | all |  | "generalOfferScreenId", "duettoPreRamadan"; "tabId", "telecomOffersFragment" |
| `EDU` | EducationServicesActivity | all | "EDU_Enable" |  |
| `EmeraldDistribute` | FamilyDistributeActivity | POSTPAID, FAMILY |  |  |
| `emeraldSpecialDeals` | EmeraldSpecialDealsActivity | POSTPAID, FAMILY |  |  |
| `emeraldSpins` | EmeraldSpinsActivity | emptySet |  |  |
| `EmeraldTransfer` | EmeraldFamilyTransferActivity | POSTPAID, FAMILY |  |  |
| `eoyRecharge` | GeneralOfferActivity | emptySet |  | "generalOfferScreenId", "eoyRecharge" |
| `erada_routing` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "erada_routing" |
| `eshop` | CashRoutingFlutterActivity | all |  | "module", "marketplace" |
| `eshopCart` | CashRoutingFlutterActivity | all |  | "module", "marketplace"; "flutterRoute", "cart" |
| `ExploreMarketplace` | CashRoutingFlutterActivity | all |  | "module", "marketplace"; "flutterRoute", "products" |
| `FAB` | FABActivity | POSTPAID, FAMILY |  |  |
| `familyAddChild` | AddChildActivity | POSTPAID, FAMILY |  |  |
| `fanZoneAlbums` | AlahlyFanZoneActivity | all | "Ahly_Albums_Enable" | "extra", "albums_tab" |
| `fanZoneTelecomOffers` | AlahlyFanZoneActivity | all | "Ahly_Telecom_Enable" | "extra", "telecome_offers_tab" |
| `fawrybillers` | FawryTypesActivity | all |  |  |
| `fawryDonations` | DonationActivity | all |  |  |
| `FifaWorldCup` | OffersActivity | all |  | "offerScreenId", "fifaWorldCup" |
| `fiveG` | FiveGActivity | all |  |  |
| `FiveGBooster` | GeneralOfferActivity | all | "five_g_booster_enable" | "generalOfferScreenId", "booster5G" |
| `force_update` | GeneralOfferActivity | all | "Force_Update_Enable" | "generalOfferScreenId", "force_update" |
| `freezone` | FreeZoneActivity | all |  |  |
| `gameDrops` | GameDropsActivity | all |  |  |
| `Gamification` | GamificationIntroActivity | all |  |  |
| `gatedAcquisitionVouchers` | GeneralVouchersActivity | all |  | "CATEGORY_NAME", "GATED_RAMADAN" |
| `gatedRamadanPromo` | GeneralOfferActivity | all | "Hekaya_Gated_Enable" | "generalOfferScreenId", "gatedRamadanPromo" |
| `gatedSummer26` | GeneralOfferActivity | all | "RomeoRamadan_Enable" | "generalOfferScreenId", "gatedSummer26" |
| `generalOffer` | GeneralOfferActivity | all |  |  |
| `generalVouchers` | GeneralVouchersActivity | all | "isGeneralVouchersEnabled" |  |
| `GetAllGiftsPlay` | Zero11CategoriesRevampedActivity | all |  |  |
| `gifts` | GiftsActivity | POSTPAID, FAMILY | "CRM_REVAMP_ENABLE" |  |
| `Governorate` | WinningGovernorateActivity | emptySet |  |  |
| `HappyMass` | HappyMassActivity | all | "HAPPY_MASS_ENABLE" |  |
| `harley` | HarleyCustomizePlanActivity | PREPAID, HARLEY |  |  |
| `harleyCustomizeByPrice` | HarleyCustomizeByPriceActivity | PREPAID, HARLEY |  |  |
| `hattrick_recharge` | RechargeOrPaymentActivity | POSTPAID, DEFAULT, HARLEY |  |  |
| `hazelTravels` | HazelRegisterScreenActivity | all |  |  |
| `health_tag` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "health_tag" |
| `hekaya_renew_bundle` | BundleBenefitsActivity | all |  |  |
| `hekayaBuyMixAddons` | BuyAddonsActivity | all |  |  |
| `hekayaCoins` | GeneralOfferActivity | all | "BTS_Coins_Enable" | "generalOfferScreenId", "btsCoins" |
| `HekayaCoins` | GeneralOfferActivity | all | "BTS_Coins_Enable" | "generalOfferScreenId", "btsCoins" |
| `hekayaEnt` | GeneralOfferActivity | all | "BTS_Coins_Enable" | "generalOfferScreenId", "btsCoins" |
| `hekayaHardBundling` | HekayaHardBundlingActivity | all |  |  |
| `hekayaInternationalSetLimitService` | HekayaInternationalSetLimitActivity | all |  |  |
| `HekayaPostPaid` | HekayaPostPaidEntryActivity | POSTPAID, FAMILY |  |  |
| `hekayaRamadanPromo` | GeneralOfferActivity | all | "HEKAYA_PROMO_Enable" | "generalOfferScreenId", "hekayaPromo" |
| `hekayaRenewal` | RenewalOptionsActivity | all |  |  |
| `hekayaSetLimitService` | HekayaSetLimitActivity | all |  |  |
| `hekayaUpgrade` | MigrationBundlesPerCategoryActivity | all |  |  |
| `HekayaWalletRenew` | RenewBundleWalletPinCodeActivity | emptySet |  |  |
| `home` | MainActivity | all |  | "tab_id", "0" |
| `home_5g_bundles` | FiveGActivity | all | "home_5g_bundles_enable" | "requestId", "HOME_5G_BUNDLES" |
| `home_5g_bundlesAdvisor` | FiveGAdvisorActivity | all | "home_5g_bundlesAdvisor_enable" | "requestId", "HOME_5G_BUNDLES" |
| `ibiza` | IbizaActivity | all | "COUPE_ENABLE" |  |
| `ibiza_internet_gift` | IbizaActivity | all |  | "extra", "INTERNET_GIFTS" |
| `ibiza_uno` | IbizaActivity | all |  | "extra", "SUMMER_PROMO" |
| `IbizaCallAndWin` | CallAndWinActivity | all |  |  |
| `internationalRevamp` | InternationalDigitalActivity | all |  |  |
| `InternationalServices` | InternationalServicesActivity | all |  |  |
| `InternetTroubleShoot` | InternetTroubleshootingActivity | all |  |  |
| `iReadService` | IReadServiceActivity | all |  |  |
| `islamicService` | IslamicServicesActivity | all |  |  |
| `justForMe` | SpecialOffersActivity | all |  |  |
| `kenzz` | KenzzWebViewActivity | all | "kenzz_enable" |  |
| `kolEldoniaSubscription` | KolElDoniaSubscriptionActivity | PREPAID, DEFAULT, HARLEY, FAMILY |  |  |
| `landline_request` | FvnoBundlesActivity | all |  | "request_id", "FVNO_GET_LANDLINE_BUNDELS" |
| `LandlineRequest` | FvnoBundlesActivity | all |  | "request_id", "FVNO_GET_LANDLINE_BUNDELS" |
| `Legends` | BackToSchoolActivity | all | "Legends_Enable" |  |
| `lima` | FiveGActivity | all | "lima_enable" | "requestId", "LIMA" |
| `limaAdvisor` | FiveGAdvisorActivity | all | "limaAdvisor_enable" | "requestId", "LIMA" |
| `linkVDSL` | HekayaLinkVDSLActivity | all |  |  |
| `live_chatbot` | ChatbotActivity | all | "ChatBot_Enable" |  |
| `LoadAndWin` | RechargeAndWinActivity | PREPAID, HARLEY |  |  |
| `LocateUs` | LocateUsRevampActivity | all |  |  |
| `loggedInDevices` | MyDevicesActivity | all | "LOGGED_IN_DEVICES_ENABLE_V2" |  |
| `ManageAccount` | ManageAccountsActivity | all |  |  |
| `manageEnt` | ManageEntServicesActivity | FAMILY |  |  |
| `MarketplaceProductDetails` | CashRoutingFlutterActivity | all |  | "module", "marketplace"; "flutterRoute", "productDetails" |
| `Mashreq_CVM_Gifts` | VoucherGiftsActivity | all |  | "requestId", "SIGMENTED_PRODUCT" |
| `MashreqBankHome` | MashreqBankActivity | all |  |  |
| `mashreqOnboarding` | MashreqBankActivity | all |  | "extra", "wallet" |
| `MEGA_MIX` | MegaMixGiftActivity | emptySet |  |  |
| `MEGA_MIX` | MegaMixGiftActivity | emptySet |  |  |
| `menuElgeneh` | MenuElGeniehActivity | PREPAID, HARLEY | "MenuElGeneh_Enable" |  |
| `metconRamadan` | GeneralOfferActivity | emptySet |  | "generalOfferScreenId", "VipeRamadan" |
| `MI_DCB` | MiConverterActivity | all | "MI_DCB_Enable" | "extra", "MI_DCB_TAB" |
| `MI_UNITS` | MiConverterActivity | all | "MI_UNITS_Enable" | "extra", "MI_UNITS_TAB" |
| `MiCategories` | MobileInternetActivity | all |  | "targetScreen", "CATEGORIES_SCREEN" |
| `migrateEnt` | MigrateEntBundlesActivity | FAMILY |  |  |
| `migration` | MigrationCategoriesActivity | all |  |  |
| `minionBundle` | BundlesActivity | all | "minion_bundle_enable" | "bundleScreenId", "minionBundle" |
| `MiProducts` | MobileInternetActivity | all |  | "targetScreen", "PRODUCTS_SCREEN" |
| `mixAddonsView` | MixAddonsActivity | all |  |  |
| `mixedCart` | OnlineShopActivity | all |  |  |
| `monaco` | MonacoActivity | all | "MONACO_ENABLE" |  |
| `Money_Back` | MyBalanceActivity | all |  |  |
| `MonteCarloCustomize` | MonteCarloCustomizeActivity | all |  |  |
| `MonteCarloSnapchat` | GeneralOfferActivity | all | "MonteCarlo_Snapchat_Enable" | "generalOfferScreenId", "monte_carlo_snapchat_offer" |
| `MonteCarloUnoExtraOffers` | MonteCarloUnoExtraOffersActivity | all |  |  |
| `more` | MainActivity | all |  | "tab_id", "4" |
| `morePoints` | MainActivity | all |  | "tab_id", "3" |
| `MusicShuffle` | MusicShuffleActivity | all | "MusicShuffle_Enable" |  |
| `mustang` | MustangOffersActivity | emptySet |  |  |
| `My_Account` | MyAccountPrepaidActivity | PREPAID, HARLEY |  |  |
| `my_account_postpaid` | MyAccountPostpaidActivity | POSTPAID, FAMILY |  |  |
| `myLocations` | MyLocationsActivity | all |  |  |
| `myServices` | MainActivity | all |  | "tab_id", "1" |
| `MyUsage` | ConsumptionActivity | all |  |  |
| `NetworkTool` | SpeedTestActivity | all |  |  |
| `new_eid_shahrazad` | AlfMegaWMagaActivity | all | "Shahrazad_Eid_Enable" | "requestId", "SHAHRAZAD_EID" |
| `new_ramadan_shahrazad` | AlfMegaWMagaActivity | all | "Shahrazad_Ramdan_Enable" | "requestId", "SHAHRAZAD_RAMADAN" |
| `newBtsWheel` | GeneralOfferActivity | all | "spin_the_wheel_enable" | "generalOfferScreenId", "newBtsWheel" |
| `news` | NewsActivity | all |  |  |
| `NewStiletto` | DailyGiftsActivity | all | "Stiletto_Offer_Enable" |  |
| `NewStiletto` | GeneralOfferActivity | all | "Stiletto_New_Offer_Enable" | "generalOfferScreenId", "NewStiletto" |
| `NonEligibleTwistUsers` | TwistMusicActivity | all | "DCB_SERVICES_ENABLE" |  |
| `notifications` | NotificationsActivity | all |  |  |
| `offerDetails` | PointsActivity | all |  |  |
| `Offers` | MainActivity | all |  | "tab_id", "3" |
| `offers` | MainActivity | all |  | "tab_id", "3" |
| `onlineShoppingCard` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "onlineShoppingCard" |
| `OOCBrainView` | AlNotaActivity | all |  |  |
| `OOCServices` | AlNotaActivity | PREPAID, HARLEY |  |  |
| `otherServices` | AdminToolActivity | all |  | "scopeId", "19"; "screenTitle", "side_menu_call_services" |
| `ParentalControl` | ServicesActivity | all |  | "servicesScreenId", "ParentalControl" |
| `partners` | PartnersActivity | POSTPAID, FAMILY |  |  |
| `PayBill` | RechargeOrPaymentActivity | POSTPAID, FAMILY |  |  |
| `PayBillCC` | PayBillActivity | PREPAID, HARLEY |  |  |
| `PayBillForOthers` | PayBillForOtherEntryActivity | PREPAID, POSTPAID, HARLEY, FAMILY |  |  |
| `payCredit` | PayBillActivity | PREPAID, HARLEY |  |  |
| `payHome` | HomeCollectionActivity | PREPAID, HARLEY |  |  |
| `PaymentManagment` | ManageCreditCardsActivity | all |  |  |
| `PaymentModuleScreen` | PaymentModuleActivity | all |  |  |
| `pendingRequests` | AddChildPendingRequestActivity | all |  |  |
| `PIXEL_FREESERVICE` | MultipleVASActivity | all |  |  |
| `pixelBundles` | ManageBundleFragment | all |  | "extra", "" |
| `pixelCashBack` | CashBackActivity | all |  |  |
| `pixelExtraAddon` | ExtraUnitsActivity | all |  |  |
| `pixelMiHome` | MiConverterActivity | all |  |  |
| `Platform_Offers` | MiOffersActivity | all | "Stiletto_Offer_Enable" |  |
| `plutoKers` | PlutoKersActivity | all | "ESIM_SWAP_Enabled" |  |
| `postPaidMigration` | PostPaidMigrationBundelsActivity | all | "postPaidMigration_Enable" |  |
| `primoGifts` | HostActivity | all | "my_gifts_enable" | "hostScreenId", "myGifts"; "requestId", "GIFT_SURVEY_GIFTS" |
| `PrimoRamadan` | OffersActivity | all | "primo_ramadan_enable" | "offerScreenId", "primoRamadanGifts" |
| `promo` | PromoCodesActivity | POSTPAID, DEFAULT |  |  |
| `purchasedAddons` | PurchasedAddonsCategoriesActivity | all |  |  |
| `PurchasedCallTones` | PurchaseCallTonesBottomSheet | all |  | "CATEGORY", "" |
| `rabbit` | RabbitWebViewActivity | all | "rabbit_enable" |  |
| `rakam1` | EntertainmentLandingActivity | all |  |  |
| `RamadanOffers` | HattrickIntermediateActivity | all |  |  |
| `ramadanRiddles` | RamadanRiddlesActivity | all | "Ramadan_Riddles_Enable" |  |
| `RBT` | CallToneLandingActivity | all |  |  |
| `RBTcallTone` | CategoryTonesActivity | all |  | "categoryId", "" |
| `Recharge` | RechargeOrPaymentActivity | all |  |  |
| `rechargeCash` | CashRechargeActivity | all |  |  |
| `rechargeCredit` | RechargePrepaidCreditCardActivity | POSTPAID, FAMILY |  |  |
| `rechargeGifts` | RechargOffersGiftsActivity | DEFAULT |  |  |
| `RechargeOrPaymentActivityID` | RechargeOrPaymentActivity | POSTPAID, DEFAULT, HARLEY |  |  |
| `rechargePrepaid` | RechagePrepaidActivity | PREPAID, HARLEY |  |  |
| `rechargePrepaidCredit` | RechargePrepaidCreditCardActivity | PREPAID, HARLEY |  |  |
| `rechargePrepaidScratch` | RechagePrepaidActivity | PREPAID, HARLEY |  |  |
| `rechargeScratch` | RechargePostpaidActivity | POSTPAID, FAMILY |  |  |
| `referFriend` | ReferalAndIncentiveActivity | PREPAID, HARLEY |  |  |
| `religion` | WebBaseActivity | all | "Religion_Enable" | "CORNER_URL", "https://etisalat.com.eg"; "title", "religion" |
| `reportIssues` | AllCategoriesActivity | all |  |  |
| `requestVDSL` | HekayaRequestVDSLActivity | all |  |  |
| `reserveOnlineAppointment` | ReserveOnlineAppointmentActivity | all |  |  |
| `revoViewNew` | PassMainActivity | all |  |  |
| `roaming` | RoamingAndInternationalActivity | all |  |  |
| `roamingBundles` | RoamingSeasonalOffersActivity | all | "Roaming_Offers_Enable" | "SCREEN_TYPE", "ROAMING" |
| `roamingHead` | RoamingOptionsScreen | all |  |  |
| `RoamingMain` | RoamingAndInternationalActivity | all |  |  |
| `RoamingNew` | RoamingBundleActivity | all |  |  |
| `RoamingNew` | RoamingBundleActivity | all |  |  |
| `RoamingSettings` | RoamingSettingsActivity | all |  |  |
| `RTIM_GIFTS` | VoucherGiftsActivity | all |  |  |
| `ScanNFCElectricity` | ScanNFCActivity | all |  |  |
| `ScratchCard` | ScratchCardPaymentActivity | PREPAID, HARLEY |  |  |
| `ScratchCard` | RechagePrepaidActivity | PREPAID, HARLEY |  |  |
| `seaShell` | OffersActivity | all |  | "offerScreenId", "seashell" |
| `Seasonal_Offers_New` | GeneralOfferActivity | all | "Seasonal_Offers_New_Enable" | "generalOfferScreenId", "Seasonal_Offers_New" |
| `sendMoney` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "sendMoney" |
| `Service7070` | Service7070Activity | all |  |  |
| `settings` | SettingActivity | all |  |  |
| `shareVDSL` | HekayaShareVDSLActivity | all |  |  |
| `Sharmoofers` | EntertainmentLandingActivity | all |  |  |
| `shopNow` | CashRoutingFlutterActivity | all |  | "module", "marketplace" |
| `shopOrders` | CashRoutingFlutterActivity | all |  | "module", "marketplace"; "flutterRoute", "orders" |
| `SIMSwap` | EsimActivity | all | "ESIM_SWAP_Enabled" |  |
| `smsAlerts` | AlertsActivity | all |  |  |
| `SnowPromo` | GeneralOfferActivity | all | "Snow_Offer_Enable" | "generalOfferScreenId", "SnowPromo" |
| `specificFawryBiller` | FawryInputsActivity | all |  |  |
| `specificNFCFawryBiller` | NFCBillersCompaniesActivity | all |  |  |
| `SpocAppServicesID` | SpocAppServicesActivity | all |  |  |
| `spocTrackingRequest` | SpocAppMyRequestsActivity | all |  |  |
| `sportPage` | SportsHomeActivity | all |  |  |
| `sports` | TwistSportsActivity | all |  |  |
| `starFish` | GeneralOfferActivity | all | "starFish_Enable" | "generalOfferScreenId", "monte_carlo_uno" |
| `Stiletto` | StilettoActivity | all | "Stiletto_Offer_Enable" |  |
| `SubscribedServices` | MainActivity | all |  | "tab_id", "1" |
| `SubServices` | MainActivity | all |  | "tab_id", "1" |
| `Summer_Snapchat` | GeneralOfferActivity | all | "MonteCarlo_Snapchat_Redeem_Enable" | "generalOfferScreenId", "monte_carlo_snapchat_redeem_offer" |
| `SummerStiletto` | OffersActivity | all |  | "offerScreenId", "SummerStiletto" |
| `support` | AllCategoriesActivity | all |  |  |
| `survey` | StartSurveyActivity | all |  |  |
| `SurveyTool` | SurveyToolActivity | all |  |  |
| `SydneyRamadan` | GeneralOfferActivity | all | "SydneyRamadan_Enable" | "generalOfferScreenId", "SydneyRamadan" |
| `TipsSection` | DailyTipsActivity | PREPAID, HARLEY | "Daily_Tip_Enable" |  |
| `titan` | TitanLandingActivity | DEFAULT | "Titan_Enable" |  |
| `TitansWallet` | TitanCashBackGiftActivity | emptySet |  |  |
| `tod` | TodGiftActivity | POSTPAID, DEFAULT |  |  |
| `travelling_abroad_personal` | RoamingSeasonalOffersActivity | all | "Roaming_Seasonal_Enable" | "SCREEN_TYPE", "SEASONAL" |
| `tv` | TVActivity | all |  |  |
| `Twist_MOP` | VoucherGiftsActivity | all |  | "requestId", "TWIST_MOP_INQUIRY" |
| `Twist_Offers` | VoucherGiftsActivity | all |  |  |
| `TYPH_BUY_ADDON` | BuyAddonsActivity | all |  | "HEKAYA_ACTION_TYPE", "TYPH_BUY_ADDON" |
| `unityChangeService` | SocialStreamActivity | HARLEY |  | "operationId", "CHANGE_SERVICE_DUMMY" |
| `uno_new` | AvengersOfferActivity | all | "Avengers_Enable" |  |
| `UpdateVersion` | UpdateVersionActivity | all |  |  |
| `upgradeMyBundle` | UpgradeMyBundleActivity | all |  |  |
| `userBills` | FawryTypesActivity | all |  |  |
| `vdslOffer` | VdslOffersActivity | all |  |  |
| `VDSLRequest` | VdslOffersActivity | all |  |  |
| `viewBill` | PayBillActivity | POSTPAID, FAMILY |  |  |
| `vogue` | VogueActivity | PREPAID, HARLEY |  |  |
| `vouchersHistory` | MeezaVouchersHistoryActivity | all |  |  |
| `vouge_pixel` | GeneralOfferActivity | all | "Vogue_Enable" | "generalOfferScreenId", "vouge_pixel" |
| `vouge_pixel_renew` | GeneralOfferActivity | all | "Vogue_Enable" | "generalOfferScreenId", "vouge_pixel_renew" |
| `vucci` | FiveGActivity | all | "vucci_enable" | "requestId", "VUCCI" |
| `vucciAdvisor` | FiveGAdvisorActivity | all | "vucciAdvisor_enable" | "requestId", "vucci" |
| `VULK_BUY_ADDON` | BuyAddonsActivity | all |  | "HEKAYA_ACTION_TYPE", "VULK_BUY_ADDON" |
| `waffarha` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "waffarha"; "screenID", "waffarha" |
| `waffarhaHistory` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "waffarha"; "screenID", "waffarhaHistory" |
| `waffarhaOfferDetails` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "waffarha"; "screenID", "WaffarhaOfferDetails" |
| `WaffarhaOffers` | CashRoutingFlutterActivity | all |  | "module", "cash"; "flutterRoute", "waffarha"; "screenID", "WaffarhaOffers" |
| `WalletGifts` | WalletGiftsActivity | all | "Wallet_Gift_Enabled" |  |
| `walletHome` | MainActivity | all |  | "tab_id", "2" |
| `walletRegistration` | WalletRegistrationStepsActivity | all |  |  |
| `wifiCalling` | GeneralOfferActivity | all | "WifiCalling_Offer_Enable" | "generalOfferScreenId", "wifiCalling" |
| `XRP_Voucher` | VoucherGiftActivity | all | "XRP_Voucher_Enable" |  |
| `yAddons` | HarleyAddOnsActivity | HARLEY |  |  |
