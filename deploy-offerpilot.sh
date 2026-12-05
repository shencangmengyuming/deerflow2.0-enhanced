#!/bin/bash

# OfferPilot Python Backend - Docker Deployment Script

set -e

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

echo "============================================================"
echo "OfferPilot Python Backend - Docker Deployment"
echo "============================================================"
echo ""

# Check if Docker is installed
if ! command -v docker &> /dev/null; then
    echo -e "${RED}Error: Docker is not installed${NC}"
    exit 1
fi

if ! command -v docker-compose &> /dev/null; then
    echo -e "${RED}Error: Docker Compose is not installed${NC}"
    exit 1
fi

# Parse command
COMMAND=${1:-help}

case $COMMAND in
    build)
        echo -e "${GREEN}Building Docker image...${NC}"
        docker build -f Dockerfile.offerpilot -t offerpilot-python:latest .
        echo -e "${GREEN}✓ Build complete${NC}"
        ;;

    up)
        echo -e "${GREEN}Starting OfferPilot services...${NC}"
        docker-compose -f docker-compose.offerpilot.yml up -d
        echo ""
        echo -e "${GREEN}✓ Services started${NC}"
        echo ""
        echo "Services running:"
        echo "  - OfferPilot API: http://localhost:8081"
        echo "  - Nginx proxy: http://localhost:80"
        echo ""
        echo "View logs: ./deploy-offerpilot.sh logs"
        echo "Check status: ./deploy-offerpilot.sh status"
        ;;

    down)
        echo -e "${YELLOW}Stopping OfferPilot services...${NC}"
        docker-compose -f docker-compose.offerpilot.yml down
        echo -e "${GREEN}✓ Services stopped${NC}"
        ;;

    restart)
        echo -e "${YELLOW}Restarting OfferPilot services...${NC}"
        docker-compose -f docker-compose.offerpilot.yml restart
        echo -e "${GREEN}✓ Services restarted${NC}"
        ;;

    logs)
        docker-compose -f docker-compose.offerpilot.yml logs -f offerpilot-python
        ;;

    status)
        echo -e "${GREEN}Service Status:${NC}"
        docker-compose -f docker-compose.offerpilot.yml ps
        echo ""
        echo -e "${GREEN}Health Check:${NC}"
        curl -s http://localhost:8081/health | python3 -m json.tool || echo "Service not responding"
        ;;

    test)
        echo -e "${GREEN}Testing OfferPilot API...${NC}"
        echo ""

        # Health check
        echo "1. Health check:"
        curl -s http://localhost:8081/health | python3 -m json.tool
        echo ""

        # Create session
        echo "2. Create session:"
        SESSION_RESPONSE=$(curl -s -X POST http://localhost:8081/api/session)
        echo $SESSION_RESPONSE | python3 -m json.tool
        SESSION_ID=$(echo $SESSION_RESPONSE | python3 -c "import sys, json; print(json.load(sys.stdin)['sessionId'])")
        echo ""

        echo "3. All tests passed ✓"
        ;;

    clean)
        echo -e "${YELLOW}Cleaning up containers and volumes...${NC}"
        docker-compose -f docker-compose.offerpilot.yml down -v
        echo -e "${GREEN}✓ Cleanup complete${NC}"
        ;;

    shell)
        echo -e "${GREEN}Opening shell in OfferPilot container...${NC}"
        docker-compose -f docker-compose.offerpilot.yml exec offerpilot-python /bin/bash
        ;;

    help|*)
        echo "Usage: ./deploy-offerpilot.sh [command]"
        echo ""
        echo "Commands:"
        echo "  build      - Build Docker image"
        echo "  up         - Start services"
        echo "  down       - Stop services"
        echo "  restart    - Restart services"
        echo "  logs       - View logs"
        echo "  status     - Check service status"
        echo "  test       - Run API tests"
        echo "  clean      - Clean up containers and volumes"
        echo "  shell      - Open shell in container"
        echo "  help       - Show this help"
        echo ""
        echo "Examples:"
        echo "  ./deploy-offerpilot.sh build    # Build image"
        echo "  ./deploy-offerpilot.sh up       # Start services"
        echo "  ./deploy-offerpilot.sh logs     # View logs"
        echo "  ./deploy-offerpilot.sh status   # Check status"
        ;;
esac
