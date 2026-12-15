from ninja import Router

from .routers import account, auth, delegations

router = Router()

router.add_router('/', account.router, tags=['Account'])
router.add_router('/auth/', auth.router, tags=['Authentication'])
router.add_router('/delegations/', delegations.router, tags=['Acting as'])
